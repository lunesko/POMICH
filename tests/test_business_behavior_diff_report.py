import unittest

from scripts.business_behavior_diff import RULES, render


class BusinessBehaviorReportTest(unittest.TestCase):
    def setUp(self):
        self.expected = {key: expected for key, (_, expected) in RULES.items()}
        self.key = next(iter(RULES))

    def render_with(self, left, right):
        return render(left, right, "a" * 40, "b" * 40)

    def test_regression(self):
        report = self.render_with(self.expected, self.expected | {self.key: not self.expected[self.key]})
        self.assertIn("**Regressed**", report)

    def test_fixed(self):
        report = self.render_with(self.expected | {self.key: not self.expected[self.key]}, self.expected)
        self.assertIn("**Fixed**", report)

    def test_existing_and_unchanged(self):
        broken = self.expected | {self.key: not self.expected[self.key]}
        report = self.render_with(broken, broken)
        self.assertIn("Already failing", report)
        self.assertIn("Unchanged", report)
        self.assertNotIn("**Regressed**", report)

    def test_missing_and_non_boolean_are_unavailable(self):
        for bad in ({}, {self.key: 1}):
            report = self.render_with(self.expected, bad)
            self.assertIn("Unavailable", report)
            self.assertNotIn("**Regressed**", report)

    def test_reports_do_not_include_arbitrary_observations(self):
        report = self.render_with(self.expected, {self.key: "private-payload"})
        self.assertNotIn("private-payload", report)
