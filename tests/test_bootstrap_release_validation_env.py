import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from src.bootstrap_release_validation_env import bootstrap_env_file, format_next_step


class BootstrapReleaseValidationEnvTests(unittest.TestCase):
    def test_bootstrap_env_file_writes_destination(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            destination = Path(tmpdir) / '.env.production.local'
            path = bootstrap_env_file(
                destination=destination,
                endpoint='https://staging.example.test/infer',
                api_key='secret-token',
                timeout_seconds=7.5,
            )
            content = destination.read_text(encoding='utf-8')

        self.assertEqual(path, destination)
        self.assertIn('BENCHMARK_PRODUCTION_ENDPOINT=https://staging.example.test/infer', content)
        self.assertIn('BENCHMARK_PRODUCTION_API_KEY=secret-token', content)
        self.assertIn('BENCHMARK_PRODUCTION_TIMEOUT_SECONDS=7.5', content)

    def test_bootstrap_env_file_requires_force_to_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            destination = Path(tmpdir) / '.env.production.local'
            destination.write_text('existing', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'already exists'):
                bootstrap_env_file(destination=destination)

    def test_format_next_step_mentions_release_validation_command(self) -> None:
        message = format_next_step('.env.production.local')

        self.assertIn('Next step:', message)
        self.assertIn('python -m src.release_validation', message)
        self.assertIn('--env-file .env.production.local', message)

    def test_cli_prints_next_step_after_bootstrap(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            destination = Path(tmpdir) / '.env.production.local'
            completed = subprocess.run(
                [
                    sys.executable,
                    '-m',
                    'src.bootstrap_release_validation_env',
                    '--destination',
                    str(destination),
                ],
                capture_output=True,
                check=False,
                text=True,
            )

        self.assertEqual(completed.returncode, 0)
        self.assertIn('Next step:', completed.stdout)
        self.assertIn(str(destination), completed.stdout)


if __name__ == '__main__':
    unittest.main()
