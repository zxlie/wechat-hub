"""Standalone Linux integration test. Use a disposable unprivileged CI runner."""

import json
import os
import pwd
import socketserver
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RELEASE = "v0.2.2"
URL = "https://github.com/zxlie/wechat-hub.git"


def smoke(base):
    remote = base / "receiver"
    remote.mkdir()
    env = {
        "HOME": str(base),
        "PATH": f"{base}:/usr/bin:/bin",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_ALLOW_PROTOCOL": "file",
    }

    def run(*args):
        return subprocess.check_output(args, env=env, cwd=ROOT, text=True, timeout=60)

    # Tag this exact CI commit in a temporary repo, leaving the checkout untouched.
    fixture = base / "fixture.git"
    run(
        "git", "clone", "--bare", "-q", "--no-tags", "--depth=1", ROOT.as_uri(), fixture
    )
    run("git", "-C", fixture, "tag", RELEASE)
    run(
        "git",
        "config",
        "--file",
        remote / ".gitconfig",
        f"url.{fixture.as_uri()}.insteadOf",
        URL,
    )

    for key in ("host", "client"):
        run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", base / key)
    user = pwd.getpwuid(os.getuid()).pw_name
    config = base / "sshd_config"
    config.write_text(f"""HostKey {base}/host
AuthorizedKeysFile {base}/client.pub
AllowUsers {user}
AuthenticationMethods publickey
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitUserRC no
PermitTTY no
DisableForwarding yes
ForceCommand cd {remote} && exec env -i HOME={remote} PATH=/usr/bin:/bin GIT_CONFIG_NOSYSTEM=1 GIT_ALLOW_PROTOCOL=file /bin/sh -c "$SSH_ORIGINAL_COMMAND"
""")

    class Connection(socketserver.BaseRequestHandler):
        def handle(self):
            # inetd mode handles just the accepted socket, without a system daemon.
            subprocess.run(
                [os.environ.get("SSHD", "/usr/sbin/sshd"), "-i", "-e", "-f", config],
                stdin=self.request,
                stdout=self.request,
                env=env,
                cwd=base,
                timeout=65,
                check=True,
            )

    with socketserver.TCPServer(("127.0.0.1", 0), Connection) as server:
        port = server.server_address[1]
        (base / "known_hosts").write_text(
            f"[127.0.0.1]:{port} " + (base / "host.pub").read_text()
        )
        (base / "client_config").write_text(f"""Host fixture
HostName 127.0.0.1
Port {port}
User {user}
IdentityFile {base}/client
IdentitiesOnly yes
StrictHostKeyChecking yes
UserKnownHostsFile {base}/known_hosts
GlobalKnownHostsFile /dev/null
""")
        ssh = base / "ssh"
        ssh.write_text(f'#!/bin/sh\nexec /usr/bin/ssh -F {base}/client_config "$@"\n')
        ssh.chmod(0o700)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            exercise(run, base, remote)
        finally:
            server.shutdown()
            thread.join()


def exercise(run, base, remote):
    def cli(*args):
        return json.loads(run(sys.executable, "-B", "-m", "wechat_hub", *args))

    source = base / "sample export"
    (source / "media").mkdir(parents=True)
    with (source / "messages.jsonl").open("w") as out:
        for kind in ("image", "voice", "video"):
            path = "media/" + kind
            (source / path).write_bytes(kind.encode())
            print(
                json.dumps(dict(id=kind, chat="test", time=1, kind=kind, media=[path])),
                file=out,
            )
    first = cli(
        "init",
        "--pair",
        "--host",
        "fixture",
        "--all-chats",
        "--since",
        "0",
        "--authorized",
        "--source",
        str(source),
    )
    assert first["accepted"] == first["uploaded"] == 3, first
    assert (remote / ".wechat-hub/hub/hub.sqlite3").is_file()
    assert not (base / ".wechat-hub/hub").exists()
    repeat = cli("sync")
    assert repeat["accepted"] == repeat["uploaded"] == 0, repeat
    audit = cli("verify", "--host", "fixture")
    assert audit["records"] == audit["blobs"] == 3, audit
    assert audit["missing"] == audit["corrupt"] == audit["unavailable"] == 0, audit
    print("Loopback SSH pairing, media, replay and verification passed", audit)


if __name__ == "__main__":
    if sys.platform != "linux" or os.getuid() == 0 or not __debug__:
        raise SystemExit("Run as an unprivileged Linux user with assertions enabled")
    # OpenSSH checks every parent up to the user's home for unsafe permissions.
    with tempfile.TemporaryDirectory(dir=Path.home()) as folder:
        smoke(Path(folder))
