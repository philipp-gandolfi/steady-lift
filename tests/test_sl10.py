"""Offline regression checks for E-A9 and the T1–T7 handoff.

These unittest cases also run under pytest. The standard-library runner permits
targeted verification when the optional development packages are unavailable.
"""

from __future__ import annotations

import csv
import io
import json
import shutil
import tomllib
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pandas as pd
import yaml

from steady_lift.cli import main
from steady_lift.core.render import (
    DISCLAIMER,
    environment,
    prose_date,
    prose_timestamp,
    write_csv,
)
from steady_lift.snapshot.models import Portfolio
from steady_lift.snapshot.pipeline import build, compare
from steady_lift.snapshot.report import band_text, change_text, render, value_text
from steady_lift.visibility.config import load_settings
from steady_lift.visibility.generator import ReplaySpec, journeys, write_batch

ROOT = Path(__file__).resolve().parents[1]


def refuse_network(*args: object, **kwargs: object) -> None:
    """Fail any attempted network connection during the regression tests."""
    raise AssertionError("SL10 tests must remain offline")


class SL10Tests(unittest.TestCase):
    """Exercise every requested change with real fixtures and output readers."""

    @classmethod
    def setUpClass(cls) -> None:
        """Build all three modules once with sockets blocked."""
        cls.temp = TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.folder = Path(cls.temp.name)
        for target in ("socket.socket.connect", "socket.create_connection"):
            blocker = patch(target, refuse_network)
            blocker.start()
            cls.addClassCleanup(blocker.stop)
        pin = patch.dict("os.environ", {"STEADY_LIFT_HOME": str(ROOT)})
        pin.start()
        cls.addClassCleanup(pin.stop)
        cls.portfolio = build(ROOT, ROOT / "absent.csv", ROOT / "absent.json", True)
        cls.output = cls.folder / "site"
        render(cls.portfolio, ROOT, cls.output / "snapshot")
        commands = [
            [
                "dependency",
                "--agency-subtier",
                "97AS",
                "--fiscal-year",
                "2025",
                "--top",
                "50",
                "--out",
                str(cls.output / "dependency"),
                "--offline",
            ],
            [
                "visibility",
                "--input",
                str(ROOT / "data/synthetic/synthetic_milestones.csv"),
                "--out",
                str(cls.output / "visibility"),
                "--offline",
            ],
            ["site", "--out", str(cls.output)],
        ]
        with redirect_stdout(io.StringIO()):
            for command in commands:
                if main(command) != 0:
                    raise AssertionError(f"offline build failed: {command[0]}")

    def test_t1_english_dates_ignore_locale_and_accept_iso_timestamps(self) -> None:
        """Use full English month names without a leading zero."""
        self.assertEqual(prose_date("2026-12-04T12:00:00Z"), "4 December 2026")
        self.assertEqual(prose_date(date(2026, 1, 9)), "9 January 2026")
        self.assertEqual(prose_timestamp("2026-12-04T12:07:00Z"), "4 December 2026 1207 UTC")
        self.assertEqual(
            prose_timestamp("2026-12-04T12:07:00+05:30"), "4 December 2026 1207 UTC+05:30"
        )
        self.assertEqual(prose_date("not a date"), "not a date")
        self.assertEqual(prose_timestamp("not a time"), "not a time")

    def test_t1_html_prose_changes_while_machine_dates_stay_iso(self) -> None:
        """Check the module shell, site cards, source lists and data tables."""
        for path in self.output.rglob("*.html"):
            html = path.read_text(encoding="utf-8")
            self.assertNotIn("Report generated 2026-", html, path)
            self.assertNotIn("· retrieved 2026-", html, path)
        snapshot = (self.output / "snapshot/index.html").read_text()
        self.assertIn("Report generated 4 December 2026", snapshot)
        self.assertIn("generated 4 December 2026", (self.output / "index.html").read_text())
        for module in ("snapshot", "dependency", "visibility"):
            payload = json.loads((self.output / module / "findings.json").read_text())
            self.assertRegex(payload["generated_at"], r"^2026-\d{2}-\d{2}T")
        visibility = (self.output / "visibility/index.html").read_text()
        self.assertIn("Cutoff 30 November 2026 1200 UTC", visibility)
        self.assertIn("2026-11-", visibility)  # Timeline table retains ISO dates.

    def test_t2_period_source_and_flag_only_changes_do_not_create_rows(self) -> None:
        """A new period or a separate flag cannot imply a changed observation."""
        report = self.portfolio.findings[0]
        previous = report.indicators[0]
        current = previous.model_copy(update={"period": "2027-Q1", "rationale": "New source."})
        old = report.model_copy(update={"indicators": [previous]})
        self.assertEqual(compare([current], ["new_cyber_filing"], old), [])

    def test_t2_exact_values_bands_missing_and_removed_values_are_compared(self) -> None:
        """Detect changes before display rounding and handle missing observations."""
        report = self.portfolio.findings[0]
        previous = report.indicators[0].model_copy(update={"value": 1.0000001, "band": "green"})
        old = report.model_copy(update={"indicators": [previous]})
        for updates in ({"value": 1.0000002}, {"band": "amber"}, {"value": None, "band": "n/a"}):
            current = previous.model_copy(update=updates)
            self.assertEqual(len(compare([current], [], old)), 1)
        self.assertEqual(len(compare([], [], old)), 1)
        self.assertEqual(len(compare([previous], [], old.model_copy(update={"indicators": []}))), 1)
        missing = previous.model_copy(update={"value": None, "band": "n/a"})
        self.assertEqual(compare([missing], [], old.model_copy(update={"indicators": []})), [])
        self.assertEqual(compare([previous], [], None), [])

    def test_t2_detail_and_change_cells_share_units_signs_and_band_words(self) -> None:
        """Use exact observations for HTML while preserving exported machine strings."""
        report = self.portfolio.findings[0]
        previous = report.indicators[0].model_copy(
            update={"key": "margin_trend", "unit": "pct", "value": -1.5, "band": "red"}
        )
        current = previous.model_copy(update={"value": 1234.5, "band": "green"})
        old = report.model_copy(update={"indicators": [previous]})
        change = compare([current], [], old)[0]
        self.assertIn("-1.5 pp", change_text(change, "before"))
        self.assertIn("+1,234.5 pp", change_text(change, "after"))
        self.assertIn(band_text(current), change_text(change, "after"))
        self.assertIn(value_text(current), change_text(change, "after"))
        exported = change.model_dump(mode="json")
        self.assertIn("green", exported["after"])
        self.assertNotIn("after_indicator", exported)
        self.assertNotIn("before_indicator", exported)
        dollars = current.model_copy(update={"unit": "usd", "key": "defense_obligations"})
        self.assertEqual(value_text(dollars), "$1,234")
        self.assertEqual(value_text(dollars.model_copy(update={"value": -1234.5})), "−$1,234")
        unavailable = current.model_copy(update={"value": None, "band": "n/a"})
        missing_change = compare([unavailable], [], old)[0]
        self.assertIn("Data unavailable", change_text(missing_change, "after"))

    def test_t2_unchanged_report_uses_a_sentence_instead_of_an_empty_table(self) -> None:
        """Render the empty comparison branch on a real detail page."""
        report = self.portfolio.findings[0].model_copy(
            update={"changes": [], "comparison_status": "Compared with 2026-12-01."}
        )
        portfolio = self.portfolio.model_copy(update={"findings": [report]})
        out = self.folder / "unchanged"
        render(portfolio, ROOT, out)
        html = (out / f"partners/{report.slug}.html").read_text()
        section = html.split("<h2>Changes since prior run</h2>")[1].split("</section>")[0]
        self.assertIn("No value or band changes since the prior run.", section)
        self.assertIn("Compared with 1 December 2026.", section)
        self.assertNotIn("<table", section)

    def test_t3_changed_yaml_settings_reach_both_method_pages(self) -> None:
        """Change configuration, then render through the real output paths."""
        root = self.folder / "changed-config"
        for folder in ("config", "templates", "docs", "data/reference"):
            shutil.copytree(ROOT / folder, root / folder)
        path = root / "config/thresholds.yaml"
        config = yaml.safe_load(path.read_text())
        config["snapshot"]["parameters"]["fuel_shock"]["value"] = 0.35
        conditions = config["visibility"]["bands"]["readiness"]["conditions"]
        conditions[0].update(value=93, direction="gt")
        conditions[1]["value"] = 81
        path.write_text(yaml.safe_dump(config), encoding="utf-8")
        out = self.folder / "changed-method"
        render(self.portfolio, root, out / "snapshot")
        self.assertIn("35% price increase", (out / "snapshot/method.html").read_text())
        env = environment(root)
        html = env.get_template("visibility/method.html").render(settings=load_settings(root))
        self.assertIn("above 93", html)
        self.assertIn("at or above 81", html)
        self.assertNotIn("from 90", html)

    def test_t4_csv_disclaimer_preserves_every_existing_cell_for_both_readers(self) -> None:
        """Adding metadata must not add rows or alter numbers, nulls or escaped strings."""
        rows = [{"amount": -1234.5, "name": "Example, Cargo", "missing": None}]
        before, after = self.folder / "plain.csv", self.folder / "disclaimer.csv"
        write_csv(before, list(rows[0]), iter(rows))
        write_csv(after, list(rows[0]), iter(rows), disclaimer=DISCLAIMER)
        with before.open(newline="") as first, after.open(newline="") as second:
            plain, updated = list(csv.DictReader(first)), list(csv.DictReader(second))
        self.assertEqual(len(updated), 1)
        self.assertEqual(updated[0].pop("disclaimer"), DISCLAIMER)
        self.assertEqual(plain, updated)
        pd.testing.assert_frame_equal(
            pd.read_csv(before), pd.read_csv(after).drop(columns="disclaimer")
        )

    def test_t4_every_module_csv_and_visibility_json_carry_the_footer_sentence(self) -> None:
        """Check the actual four CSV exports, including the streamed audit trail."""
        for module, name in (
            ("dependency", "findings.csv"),
            ("dependency", "audit_trail.csv"),
            ("visibility", "quality.csv"),
            ("visibility", "findings.csv"),
        ):
            path = self.output / module / name
            with path.open(newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertTrue(rows, path)
            self.assertTrue(all(row["disclaimer"] == DISCLAIMER for row in rows), path)
            frame = pd.read_csv(path)
            self.assertEqual(len(frame), len(rows))
            self.assertEqual(set(frame["disclaimer"]), {DISCLAIMER})
        data = json.loads((self.output / "visibility/findings.json").read_text())
        self.assertEqual(data["disclaimer"], DISCLAIMER)

    def test_t5_generator_and_committed_files_support_197_exported_journeys(self) -> None:
        """Regenerate to a temporary folder and check every format without editing data."""
        spec = ReplaySpec(shipments=200, seed=42)
        trips = list(journeys(spec))
        self.assertEqual(len(trips), 200)
        self.assertEqual(sum(bool(trip.rows) for trip in trips), 197)
        generated = self.folder / "regenerated"
        counts = write_batch(generated, spec)
        self.assertEqual(counts["shipments"], 197)
        for path in generated.iterdir():
            self.assertEqual(path.read_bytes(), (ROOT / "data/synthetic" / path.name).read_bytes())
        text = (ROOT / "data/synthetic/README.md").read_text()
        self.assertIn("197 fictional journeys", text)
        self.assertIn("ocean subset", text)

    def test_t6_ocean_filer_and_missing_labels_are_readable_in_html(self) -> None:
        """Inspect rendered pages while verifying that exports retain their codes."""
        for path in (self.output / "snapshot/partners").glob("*.html"):
            html = path.read_text()
            self.assertNotIn("sec_10k", html)
            self.assertNotIn("sec_20f", html)
            self.assertNotIn(">Sea ·", html)
        html = (self.output / "snapshot/partners/example-ocean-lines-plc.html").read_text()
        self.assertIn("Ocean · SEC Form 20-F filer", html)
        dependency = (self.output / "dependency/index.html").read_text()
        self.assertIn("Data unavailable", dependency)
        self.assertNotIn(">Unavailable<", dependency)
        self.assertIn("Data source: USAspending · Defense Logistics Agency (97AS)", dependency)
        visibility = (self.output / "visibility/index.html").read_text()
        self.assertIn("· Ocean</small>", visibility)
        payload = json.loads((self.output / "snapshot/findings.json").read_text())
        self.assertIn("sea", {item["mode"] for item in payload["findings"]})
        self.assertIn("sec_20f", {item["entity"]["filer_type"] for item in payload["findings"]})

    def test_t7_ci_pins_the_same_ruff_and_enforces_scoring_mapping_coverage(self) -> None:
        """Keep the CI command and exact development requirement consistent."""
        config = tomllib.loads((ROOT / "pyproject.toml").read_text())
        requirements = config["project"]["optional-dependencies"]["dev"]
        pins = [dep for dep in requirements if dep.startswith("ruff")]
        self.assertEqual(pins, ["ruff==0.17.6"])
        ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
        steps = ci["jobs"]["test"]["steps"]
        install = next(step["run"] for step in steps if step.get("name") == "Install")
        command = next(step["run"] for step in steps if step.get("name") == "Test (offline)")
        self.assertIn(pins[0], install)
        self.assertIn("--cov-fail-under=80", command)
        self.assertIn("--cov ", command)
        self.assertNotIn("--cov=steady_lift", command)
        coverage = config["tool"]["coverage"]
        self.assertTrue(coverage["run"]["branch"])
        self.assertEqual(coverage["report"]["fail_under"], 80)
        self.assertEqual(
            set(coverage["run"]["source"]),
            {
                "steady_lift.core.bands",
                "steady_lift.snapshot.scoring",
                "steady_lift.snapshot.xbrl",
                "steady_lift.dependency.awards",
                "steady_lift.dependency.matching",
                "steady_lift.dependency.revenue",
                "steady_lift.dependency.scoring",
                "steady_lift.visibility.adapters",
                "steady_lift.visibility.normalize",
                "steady_lift.visibility.checks",
                "steady_lift.visibility.quality",
            },
        )

    def test_machine_schema_and_provenance_remain_valid(self) -> None:
        """Check SL-A round-tripping after excluding HTML comparison metadata."""
        path = self.output / "snapshot/findings.json"
        portfolio = Portfolio.model_validate_json(path.read_text())
        self.assertEqual(len(portfolio.findings), 5)
        for report in portfolio.findings:
            self.assertTrue(all(item.sources for item in report.indicators))
            for change in report.changes:
                self.assertTrue(change.sources)
        self.assertNotIn("NaN", path.read_text())


if __name__ == "__main__":
    unittest.main()
