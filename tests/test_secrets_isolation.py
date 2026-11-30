"""C12 secrets isolation: FORGE_SECRETS overrides the secrets file, and FORGE_PREFLIGHT_TEST keeps a scripted
run (Ctx.__init__, redact, every load_secrets caller) from ever opening the live secrets.env."""
import os, subprocess, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "..", "bin")
sys.path.insert(0, BIN)
from forgelib import checks, common  # noqa: E402

FAKE_VALUE = "dummy-scratch-value-123456"
REDACT_VALUE = "preflight-never-reads-this"


def scratch_secrets():
    d = tempfile.mkdtemp(prefix="forge-secrets-mode-")
    path = os.path.join(d, "secrets.env")
    with open(path, "w") as f:
        f.write(f"OPENCODE_API_TOKEN={FAKE_VALUE}\nOTHER_TOKEN={REDACT_VALUE}\n")
    return path


def mode_env(**kw):
    e = {k: v for k, v in os.environ.items() if k not in ("FORGE_PREFLIGHT_TEST", "FORGE_SECRETS")}
    e.update(kw)
    return e


class SecretsOverride(unittest.TestCase):
    def test_forge_secrets_env_overrides_the_module_constant(self):
        path = scratch_secrets()
        code = (f"import os, sys\nsys.path.insert(0, {BIN!r})\n"
                "from forgelib import common\n"
                "assert common.SECRETS == os.environ['FORGE_SECRETS'], common.SECRETS\n"
                "s = common.load_secrets()\n"
                f"assert s.get('OPENCODE_API_TOKEN') == {FAKE_VALUE!r}, s\n"
                "print('ok')")
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                           env=dict(os.environ, FORGE_SECRETS=path), timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)


class PreflightTestMode(unittest.TestCase):
    def test_without_an_override_no_secrets_file_is_read(self):
        path = scratch_secrets()
        with mock.patch.dict(os.environ, mode_env(FORGE_PREFLIGHT_TEST="1"), clear=True), \
                mock.patch.object(common, "SECRETS", path):
            self.assertEqual(common.load_secrets(), {})

    def test_with_an_override_the_override_file_is_read(self):
        path = scratch_secrets()
        with mock.patch.dict(os.environ, mode_env(FORGE_PREFLIGHT_TEST="1", FORGE_SECRETS=path), clear=True), \
                mock.patch.object(common, "SECRETS", path):
            self.assertEqual(common.load_secrets().get("OPENCODE_API_TOKEN"), FAKE_VALUE)

    def test_zero_means_off_and_the_file_is_read(self):
        path = scratch_secrets()
        with mock.patch.dict(os.environ, mode_env(FORGE_PREFLIGHT_TEST="0"), clear=True), \
                mock.patch.object(common, "SECRETS", path):
            self.assertEqual(common.load_secrets().get("OPENCODE_API_TOKEN"), FAKE_VALUE)

    def test_ctx_in_test_mode_reads_no_secrets(self):
        path = scratch_secrets()
        with mock.patch.dict(os.environ, mode_env(FORGE_PREFLIGHT_TEST="1"), clear=True), \
                mock.patch.object(common, "SECRETS", path):
            self.assertEqual(checks.Ctx({}, "quick").secrets, {})

    def test_redact_in_test_mode_never_reads_the_file(self):
        path = scratch_secrets()
        with mock.patch.dict(os.environ, mode_env(FORGE_PREFLIGHT_TEST="1"), clear=True), \
                mock.patch.object(common, "SECRETS", path), mock.patch.object(common, "_secret_values", None):
            out = common.redact(f"prefix {REDACT_VALUE} suffix")
        self.assertIn(REDACT_VALUE, out)
        self.assertNotIn("<redacted>", out)

    def test_redact_with_test_mode_off_still_redacts_the_file_values(self):
        path = scratch_secrets()
        with mock.patch.dict(os.environ, mode_env(), clear=True), \
                mock.patch.object(common, "SECRETS", path), mock.patch.object(common, "_secret_values", None):
            out = common.redact(f"prefix {REDACT_VALUE} suffix")
        self.assertNotIn(REDACT_VALUE, out)
        self.assertIn("<redacted>", out)


if __name__ == "__main__":
    unittest.main()
