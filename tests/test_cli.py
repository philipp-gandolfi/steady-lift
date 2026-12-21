import unittest

from example_project.cli import main, run


class CliTest(unittest.TestCase):
    def test_run_names_the_scenario(self) -> None:
        self.assertIn("scenario: regular", run("regular"))

    def test_main_exits_zero(self) -> None:
        self.assertEqual(main(["--scenario", "regular"]), 0)


if __name__ == "__main__":
    unittest.main()
