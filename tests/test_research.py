import json
import unittest
from datetime import date, datetime, timedelta

import research as rs

TODAY = date(2026, 12, 4)  # a Friday


def project(**kw):
    p = {"id": "p1", "title": "LPSC abstract", "description": "CRISM spectra", "groups": []}
    p.update(kw)
    return p


def task(i, minutes=60, done=False, **kw):
    t = {"id": f"t{i}", "title": f"Task {i}", "done": done, "minutes": minutes, "actual_minutes": 0,
         "project_id": "p1", "group_id": ""}
    t.update(kw)
    return t


def focus(day, minutes, pid="p1", title="Task 1"):
    return {"project_id": pid, "title": title, "actual_minutes": minutes,
            "start": f"{day.isoformat()}T10:00:00", "end": f"{day.isoformat()}T11:00:00"}


class MigrateTests(unittest.TestCase):
    def test_old_files_get_defaults(self):
        data = {"projects": [{"id": "p1", "title": "x"}], "tasks": []}
        rs.migrate(data)
        self.assertEqual(data["projects"][0]["papers"], [])
        self.assertEqual(data["projects"][0]["runs"], [])
        self.assertEqual(data["completions"], [])
        self.assertEqual(data["weekly_reviews"], {})

    def test_bad_values_are_repaired(self):
        data = {"projects": [{"id": "p1", "deadline": {"date": "soon"},
                              "papers": [{"title": "A", "status": "skimmed"}], "runs": [{"what": "x"}]}]}
        rs.migrate(data)
        p = data["projects"][0]
        self.assertIsNone(p["deadline"])
        self.assertEqual(p["papers"][0]["status"], "to_read")
        self.assertIn("id", p["runs"][0])


class DeadlineTests(unittest.TestCase):
    def setUp(self):
        self.p = project()
        rs.set_deadline(self.p, "2027-01-15", "LPSC abstract", today=TODAY - timedelta(days=30))
        self.data = {"projects": [self.p], "tasks": [task(i) for i in range(1, 15)], "focus_log": []}

    def test_headline_plans_backward(self):
        st = rs.deadline_status(self.data, self.p, TODAY)
        self.assertEqual(st["days_left"], 42)
        self.assertEqual(st["open"], 14)
        # 14 h over 6 weeks
        self.assertIn("14 tasks over 6 weeks", st["headline"])
        self.assertIn("about 2 h/week", st["headline"])

    def test_behind_when_pace_is_too_slow(self):
        st = rs.deadline_status(self.data, self.p, TODAY)
        self.assertEqual(st["status"], "behind")
        self.assertTrue(any("two weeks" in r for r in st["reasons"]))

    def test_on_track_with_enough_focus_time(self):
        self.data["focus_log"] = [focus(TODAY - timedelta(days=d), 60) for d in range(0, 14, 2)]
        st = rs.deadline_status(self.data, self.p, TODAY)
        self.assertEqual(st["status"], "on_track", st)

    def test_no_pace_judgement_in_the_first_week(self):
        rs.set_deadline(self.p, "2027-01-15", "LPSC", today=TODAY)
        self.p["deadline"]["set_on"] = TODAY.isoformat()
        self.assertEqual(rs.deadline_status(self.data, self.p, TODAY)["status"], "on_track")

    def test_overdue_task_means_behind(self):
        self.p["deadline"]["set_on"] = TODAY.isoformat()
        self.data["tasks"][0]["due"] = "2026-12-01T17:00"
        st = rs.deadline_status(self.data, self.p, TODAY)
        self.assertEqual(st["status"], "behind")
        self.assertEqual(st["overdue"], ["t1"])

    def test_no_tasks_and_past(self):
        self.data["tasks"] = []
        self.assertEqual(rs.deadline_status(self.data, self.p, TODAY)["status"], "no_tasks")
        self.data["tasks"] = [task(1)]
        self.assertEqual(rs.deadline_status(self.data, self.p, date(2027, 2, 1))["status"], "past")
        self.assertIsNone(rs.deadline_status(self.data, project(), TODAY))

    def test_backward_plan_spreads_by_effort_and_keeps_a_buffer(self):
        self.data["tasks"][0]["due"] = "2026-12-10T09:00"
        plan = rs.backward_plan(self.data, self.p, TODAY)
        self.assertEqual(len(plan["changes"]), 13)  # the task with a date keeps it
        dues = [c["due"] for c in plan["changes"]]
        self.assertEqual(dues, sorted(dues))
        self.assertLessEqual(dues[-1], "2027-01-11T17:00")  # 4 days of buffer before Jan 15
        self.assertGreater(dues[0], TODAY.isoformat())
        n = rs.apply_backward_plan(self.data, plan)
        self.assertEqual(n, 13)
        self.assertEqual(self.data["tasks"][1]["due"], dues[0])
        self.assertEqual(self.data["tasks"][1]["reminder_minutes"], 0)

    def test_backward_plan_follows_group_order(self):
        self.p["groups"] = [{"id": "g2", "title": "Write", "order": 1}, {"id": "g1", "title": "Analyse", "order": 0}]
        self.data["tasks"] = [task(1, group_id="g2"), task(2, group_id="g1")]
        plan = rs.backward_plan(self.data, self.p, TODAY)
        self.assertEqual([c["id"] for c in plan["changes"]], ["t2", "t1"])

    def test_backward_plan_needs_a_future_deadline(self):
        with self.assertRaises(ValueError):
            rs.backward_plan(self.data, project(), TODAY)
        rs.set_deadline(self.p, TODAY)
        with self.assertRaises(ValueError):
            rs.backward_plan(self.data, self.p, TODAY)

    def test_remove_deadline(self):
        rs.set_deadline(self.p, "")
        self.assertIsNone(self.p["deadline"])

    def test_behind_projects_and_message(self):
        found = rs.behind_projects(self.data, TODAY)
        self.assertEqual([p["id"] for p, _ in found], ["p1"])
        self.assertIn("behind for LPSC abstract", rs.behind_message(*found[0]))


ARXIV_XML = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry>
<title>Hydrated  minerals in
 Jezero crater</title><published>2023-05-01T00:00:00Z</published>
<summary>We map hydrated minerals with CRISM.</summary>
<author><name>Ada Lovelace</name></author><author><name>Carl Sagan</name></author><author><name>Vera Rubin</name></author>
</entry></feed>"""

CROSSREF = json.dumps({"message": {"title": ["Dust storms on Mars"], "author": [{"given": "Pat", "family": "Lee"}],
                                   "issued": {"date-parts": [[2021, 3]]},
                                   "abstract": "<jats:p>MARCI imaging of dust.</jats:p>",
                                   "container-title": ["Icarus"]}})


class PaperTests(unittest.TestCase):
    def test_parse_ref_kinds(self):
        cases = {
            "2301.01234": ("arxiv", "2301.01234"),
            "arXiv:2301.01234v2": ("arxiv", "2301.01234v2"),
            "https://arxiv.org/pdf/2301.01234.pdf": ("arxiv", "2301.01234"),
            "astro-ph/0601001": ("arxiv", "astro-ph/0601001"),
            "10.1016/j.icarus.2021.114321": ("doi", "10.1016/j.icarus.2021.114321"),
            "https://doi.org/10.1029/2020JE006543": ("doi", "10.1029/2020JE006543"),
            "doi:10.1029/2020JE006543.": ("doi", "10.1029/2020JE006543"),
            "https://example.org/paper": ("url", "https://example.org/paper"),
            "Some paper title": ("title", "Some paper title"),
        }
        for text, (kind, rid) in cases.items():
            ref = rs.parse_ref(text)
            self.assertEqual((ref["kind"], ref["id"]), (kind, rid), text)
        with self.assertRaises(ValueError):
            rs.parse_ref("  ")

    def test_arxiv_lookup(self):
        paper = rs.new_paper("2301.01234", TODAY)
        self.assertEqual(paper["lookup"], "pending")
        urls = []
        meta = rs.fetch_metadata(paper, opener=lambda u: (urls.append(u), ARXIV_XML)[1])
        self.assertIn("export.arxiv.org", urls[0])
        rs.apply_metadata(paper, meta)
        self.assertEqual(paper["title"], "Hydrated minerals in Jezero crater")
        self.assertEqual(paper["year"], "2023")
        self.assertEqual(rs.citation(paper), "Lovelace et al. (2023)")

    def test_doi_lookup_strips_jats(self):
        paper = rs.new_paper("10.1016/j.icarus.2021.114321")
        rs.apply_metadata(paper, rs.fetch_metadata(paper, opener=lambda u: CROSSREF))
        self.assertEqual(paper["abstract"], "MARCI imaging of dust.")
        self.assertEqual(paper["authors"], ["Pat Lee"])
        self.assertEqual(paper["year"], "2021")

    def test_web_page_citation_tags_and_doi(self):
        page = ('<html><head><title>Ignored</title><meta name="citation_title" content="Page title">'
                '<meta name="citation_author" content="Kim, A"><meta name="citation_doi" content="10.1016/abc">'
                '</head></html>')
        def opener(url):
            return CROSSREF if "crossref" in url else page
        paper = rs.new_paper("https://journal.example/article/1")
        meta = rs.fetch_metadata(paper, opener=opener)
        self.assertEqual(meta["title"], "Dust storms on Mars")  # Crossref wins when the page names a DOI

    def test_summary_fills_gaps_only(self):
        paper = rs.new_paper("https://example.org/x")
        paper["title"] = "Fetched title"
        rs.apply_summary(paper, {"summary": "1. One\n2. Two\n3. Three\n4. Four", "title": "Other", "year": "2020"})
        self.assertEqual(paper["summary"], ["One", "Two", "Three"])
        self.assertEqual(paper["title"], "Fetched title")
        self.assertEqual(paper["year"], "2020")
        with self.assertRaises(ValueError):
            rs.apply_summary(paper, {"summary": []})

    def test_prompt_asks_for_lookup_without_abstract(self):
        paper = rs.new_paper("10.1/abc")
        self.assertIn("arXiv search or web tools", rs.paper_summary_prompt(paper, project()))
        paper["abstract"] = "Known"
        self.assertNotIn("arXiv search or web tools", rs.paper_summary_prompt(paper, project()))

    def test_status_follows_reading_task(self):
        p = project(papers=[])
        paper = rs.new_paper("Some title")
        paper["task_id"] = "t1"
        p["papers"].append(paper)
        data = {"projects": [p], "tasks": [task(1, actual_minutes=0)]}
        self.assertFalse(rs.sync_papers(data, TODAY))
        data["tasks"][0]["actual_seconds"] = 120
        self.assertTrue(rs.sync_papers(data, TODAY))
        self.assertEqual(paper["status"], "reading")
        data["tasks"][0]["done"] = True
        rs.sync_papers(data, TODAY)
        self.assertEqual((paper["status"], paper["read_on"]), ("read", TODAY.isoformat()))


class RunLogTests(unittest.TestCase):
    def test_filter_newest_first_by_text_and_days(self):
        runs = [rs.new_run("CRISM ratio", "binning = 2", day="2026-11-20"),
                rs.new_run("MARCI mosaic", "filter = band 4", day="2026-12-02"),
                rs.new_run("CRISM atmospheric correction", "volcano scan", day="2026-12-03")]
        self.assertEqual([r["what"] for r in rs.filter_runs(runs, today=TODAY)],
                         ["CRISM atmospheric correction", "MARCI mosaic", "CRISM ratio"])
        self.assertEqual(len(rs.filter_runs(runs, days=7, today=TODAY)), 2)
        self.assertEqual([r["what"] for r in rs.filter_runs(runs, "crism", today=TODAY)],
                         ["CRISM atmospheric correction", "CRISM ratio"])
        self.assertEqual(len(rs.filter_runs(runs, "binning 2", today=TODAY)), 1)

    def test_draft_from_hermes(self):
        runs = rs.runs_from_draft({"runs": [
            {"what": "CRISM processing", "params": {"binning": 2, "filter": "median"}, "result": "ok",
             "output": "D:/out"}, {"what": ""}, "junk"]}, TODAY)
        self.assertEqual(len(runs), 1)
        self.assertTrue(runs[0]["draft"])
        self.assertEqual(runs[0]["params"], "binning = 2\nfilter = median")
        with self.assertRaises(ValueError):
            rs.runs_from_draft({"nope": 1}, TODAY)

    def test_update_run_validates_date(self):
        run = rs.new_run("x", day=TODAY)
        rs.update_run(run, {"what": "y", "draft": False, "date": "2026-12-01"})
        self.assertEqual((run["what"], run["date"]), ("y", "2026-12-01"))
        with self.assertRaises(ValueError):
            rs.update_run(run, {"date": "tomorrow-ish"})

    def test_day_notes_and_prompt(self):
        p = project()
        data = {"focus_log": [focus(TODAY, 30, title="Process scene"), focus(TODAY, 20, title="Process scene")],
                "completions": [{"task_id": "t1", "project_id": "p1", "title": "Ratio map",
                                 "at": f"{TODAY.isoformat()}T15:00:00"}],
                "history": {TODAY.isoformat(): {"note": "long day"}}}
        known = rs.day_notes(data, p, TODAY)
        self.assertEqual(known["focus"], [("Process scene", 50)])
        self.assertEqual(known["done"], ["Ratio map"])
        prompt = rs.run_draft_prompt(p, TODAY, "ran CRISM with binning 2", known, [])
        self.assertIn("binning 2", prompt)
        self.assertIn("never invent values", prompt)


class WeeklyTests(unittest.TestCase):
    def setUp(self):
        self.active = project(id="p1", title="Active",
                              papers=[{"id": "a", "title": "Paper A", "status": "read", "read_on": "2026-12-02"}],
                              runs=[{"id": "r", "date": "2026-12-01", "what": "Run 1"},
                                    {"id": "d", "date": "2026-12-01", "what": "Draft", "draft": True}])
        self.stale = project(id="p2", title="Stale", papers=[], runs=[])
        self.data = {"projects": [self.active, self.stale],
                     "tasks": [task(1, project_id="p1"), task(2, project_id="p2")],
                     "focus_log": [focus(date(2026, 12, 1), 90), focus(date(2026, 11, 10), 30, pid="p2"),
                                   focus(date(2026, 12, 2), 15, pid="")],
                     "completions": [{"task_id": "x", "project_id": "p1", "title": "Done thing",
                                      "at": "2026-12-03T10:00:00"}]}

    def test_week_stats(self):
        s = rs.week_stats(self.data, today=TODAY)
        self.assertEqual(s["start"], "2026-11-30")
        self.assertTrue(s["is_current"])
        a = next(r for r in s["projects"] if r["id"] == "p1")
        self.assertEqual((a["focus"], a["tasks_done"], a["papers_read"], a["runs"]), (90, 1, ["Paper A"], 1))
        self.assertEqual(s["totals"]["focus"], 105)  # includes focus with no project
        self.assertEqual([r["title"] for r in s["idle"]], ["Stale"])
        self.assertEqual(s["idle"][0]["idle_days"], 24)

    def test_project_with_no_record_counts_as_idle(self):
        self.data["projects"].append(project(id="p3", title="New", papers=[], runs=[]))
        s = rs.week_stats(self.data, today=TODAY)
        self.assertIn("New", [r["title"] for r in s["idle"]])

    def test_prompt_and_clean_review(self):
        s = rs.week_stats(self.data, today=TODAY)
        prompt = rs.weekly_review_prompt(s, {"p1": ["Task 1"]})
        self.assertIn("no activity for 24 days", prompt)
        review = rs.clean_weekly_review({"summary": "Fine.", "push": [
            {"project": "active", "why": "Close", "next": ["Task 1", {"title": "Write intro", "minutes": 60}]},
            {"project": "Unknown", "next": []}]}, self.data)
        self.assertEqual(review["push"][0]["project_id"], "p1")
        self.assertEqual(review["push"][1]["project_id"], "")
        missing = rs.missing_next_steps(self.data, review)
        self.assertEqual([m["title"] for m in missing], ["Write intro"])

    def test_completions_log(self):
        data = {}
        t = task(1)
        rs.record_completion(data, t, datetime(2026, 12, 4, 9))
        rs.record_completion(data, t, datetime(2026, 12, 4, 10))
        self.assertEqual(len(data["completions"]), 1)
        rs.undo_completion(data, t)
        self.assertEqual(data["completions"], [])


if __name__ == "__main__":
    unittest.main()
