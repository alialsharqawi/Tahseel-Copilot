import unittest

from tools.team_tools import issue_body


class IssueBodyTests(unittest.TestCase):
    def test_issue_body_closes_secondary_skills(self):
        task = {
            "id": "T-TEST",
            "title": "Test task",
            "tier": "Core",
            "size": "M",
            "primary": ["DOC"],
            "secondary": ["GIT"],
            "deps": [],
            "acceptance": "The generated body is readable.",
            "refs": "README.md",
            "ai_tip": "Check the output.",
        }

        body = issue_body(task, "Ali", "Fatma", 1)

        self.assertIn("- Skills: DOC (also: GIT)", body)
        self.assertNotIn("Shared UI design baseline", body)

    def test_issue_body_adds_shared_design_baseline_for_ui_tasks(self):
        task = {
            "id": "T-UI-TEST",
            "title": "Test UI task",
            "tier": "Core",
            "size": "M",
            "primary": ["FE"],
            "secondary": ["UX"],
            "deps": [],
            "acceptance": "The generated body includes UI guidance.",
            "refs": "README.md",
            "ai_tip": "Check the output.",
        }

        body = issue_body(task, "Ali", "Fatma", 1)

        self.assertIn("## Shared UI design baseline", body)
        self.assertIn("D14 and D47", body)
        self.assertIn("anti-template guidance", body)
