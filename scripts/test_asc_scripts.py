#!/usr/bin/env python3
"""Offline tests for the App Store Connect release scripts (asc_submit, asc_preflight, release.sh's
argument parsing): App Store Connect is a fake, no key, no network.

    python3 scripts/test_asc_scripts.py

The asc_submit and release.sh tests are ported from beer-llama-ios/scripts/test_asc_scripts.py;
PreflightTests is shared with it too (keep the two in step).
"""
import contextlib, importlib.util, io, os, shutil, subprocess, sys, tempfile, unittest, urllib.parse, urllib.request
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ["ASC_KEY_PATH"] = "/nonexistent/AuthKey.p8"   # any real call would fail loudly


def _no_network(*args, **kwargs):
    raise AssertionError("a test reached urllib.request.urlopen: App Store Connect must stay faked")


urllib.request.urlopen = _no_network   # second guard: even a call made with a key never leaves the machine

VERSION, BUILD, OLD_VERSION, OLD_BUILD, NEXT_VERSION, OLDER_VERSION = "2.7", "15", "2.6", "14", "2.8", "2.5"


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeSubmitASC:
    """Answers asc_submit's calls: one version, one VALID build, the given open submissions."""

    def __init__(self, ver_state="PREPARE_FOR_SUBMISSION", subs=(), cancel_status=200, cancel_sticks=True,
                 cancel_code="STATE_ERROR", cancel_detail="", items=None, platforms=None):
        self.ver_state = ver_state
        self.cancel_code = cancel_code
        self.cancel_detail = cancel_detail
        self.items = items or {}                  # {submission id: [version ids of its items]}
        self.platforms = platforms or {}          # {submission id: platform}, default IOS
        self.subs = dict(subs)                    # {submission id: state}
        self.cancel_status = cancel_status
        self.cancel_sticks = cancel_sticks        # False: ASC accepts the cancel but the submission stays open
        self.calls = []

    @property
    def writes(self):
        return [(m, p, b) for m, p, b in self.calls if m != "GET"]

    def __call__(self, method, path, body=None):
        self.calls.append((method, path.split("?")[0], body))
        if method == "GET":
            if "/appStoreVersions?" in path:
                return 200, {"data": [{"id": "v1", "attributes": {"versionString": VERSION,
                                                                  "appStoreState": self.ver_state}}]}
            if path.startswith("/v1/builds?"):
                return 200, {"data": [{"id": "b1", "attributes": {"version": BUILD,
                                                                  "processingState": "VALID"}}]}
            if "/reviewSubmissions?" in path:
                return 200, {"data": [{"id": i, "attributes": {"state": st, "platform": self.platforms.get(i, "IOS")}}
                                      for i, st in self.subs.items()]}
            if "/reviewSubmissions/" in path and path.split("?")[0].endswith("/items"):
                sid = path.split("/")[3]
                included = "include=appStoreVersion" in path     # real ASC: links only without include
                return 200, {"data": [{"id": f"{sid}-item{n}", "relationships": {"appStoreVersion": (
                                           {"data": {"type": "appStoreVersions", "id": v} if v else None}
                                           if included else {"links": {"related": "…"}})}}
                                      for n, v in enumerate(self.items.get(sid, []))]}
            if path.endswith("/appStoreReviewDetail"):
                return 200, {"data": None}
            raise AssertionError(f"unexpected GET {path}")
        attributes = (body or {}).get("data", {}).get("attributes", {})
        if method == "PATCH" and path.startswith("/v1/reviewSubmissions/") and attributes.get("canceled"):
            if self.cancel_status != 200:
                return self.cancel_status, {"errors": [{"code": "OTHER"}, {"code": self.cancel_code,
                                                                           "detail": self.cancel_detail}]}
            if self.cancel_sticks:
                self.subs[path.rsplit("/", 1)[1]] = "CANCELED"
            return 200, {"data": {"attributes": {}}}
        if method == "PATCH" and path.startswith("/v1/reviewSubmissions/") and attributes.get("submitted"):
            return 200, {"data": {"attributes": {"state": "WAITING_FOR_REVIEW"}}}
        if method == "PATCH" and path.endswith("/relationships/build"):
            return 204, {}
        if method == "POST" and path == "/v1/reviewSubmissions":
            return 201, {"data": {"id": "new-sub"}}
        if method == "POST" and path in ("/v1/reviewSubmissionItems", "/v1/appStoreReviewDetails"):
            return 201, {"data": {"id": "new-id"}}
        raise AssertionError(f"unexpected {method} {path}")


class SubmitTests(unittest.TestCase):
    def setUp(self):
        self.sub = load("asc_submit")

    def run_main(self, fake, *args):
        self.sub.call = fake
        argv, sys.argv = sys.argv, ["asc_submit.py", *args]
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out), mock.patch.object(self.sub.time, "sleep", lambda s: None):
                self.sub.main()
        finally:
            sys.argv = argv
        return out.getvalue()

    def assertStopsBeforeAnyCall(self, *args, code=None):
        fake = FakeSubmitASC()
        with self.assertRaises(SystemExit) as stop:
            self.run_main(fake, *args)
        self.assertEqual(fake.calls, [])
        if code is not None:
            self.assertEqual(stop.exception.code, code)

    def test_help_prints_usage_and_makes_no_call(self):
        for flag in ("--help", "-h"):
            with self.subTest(flag=flag):
                fake = FakeSubmitASC()
                self.assertIn("Usage:", self.run_main(fake, flag))
                self.assertEqual(fake.calls, [])

    def test_an_unknown_flag_stops_before_any_call(self):
        for args in (["--dryrun"], ["--dry_run"], ["--check"], ["--build", BUILD, "--force"], [BUILD]):
            with self.subTest(args=args):
                self.assertStopsBeforeAnyCall(*args, code=2)

    def test_a_flag_missing_its_value_stops_before_any_call(self):
        for args in (["--build"], ["--notes"], ["--build", "--dry-run"]):
            with self.subTest(args=args):
                self.assertStopsBeforeAnyCall(*args, code=2)

    def test_notes_naming_a_missing_file_stop_before_any_call(self):
        for arg in (f"docs/appstore-review-notes-{NEXT_VERSION}9.txt", "no-such-notes.txt", "/nonexistent/notes"):
            with self.subTest(arg=arg):
                self.assertStopsBeforeAnyCall("--notes", arg)

    def test_relative_notes_resolve_against_the_repo_root(self):
        root, elsewhere = tempfile.mkdtemp(), tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root)
        self.addCleanup(shutil.rmtree, elsewhere)
        os.makedirs(os.path.join(root, "docs"))
        with open(os.path.join(root, "docs", "notes.txt"), "w") as f:
            f.write("Hello, reviewer.\n")
        self.sub.ROOT = root
        cwd = os.getcwd()
        os.chdir(elsewhere)              # like the hub-cwd `!` line
        self.addCleanup(os.chdir, cwd)
        self.assertEqual(self.sub._read_notes("docs/notes.txt"), "Hello, reviewer.")
        self.assertEqual(self.sub._read_notes("Log in is not needed"), "Log in is not needed")

    def test_notes_from_a_file_are_sent(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root)
        os.makedirs(os.path.join(root, "docs"))
        with open(os.path.join(root, "docs", "notes.txt"), "w") as f:
            f.write("Hello, reviewer.")
        self.sub.ROOT = root
        fake = FakeSubmitASC()
        self.run_main(fake, "--notes", "docs/notes.txt")
        detail = next(b for m, p, b in fake.writes if p == "/v1/appStoreReviewDetails")
        self.assertEqual(detail["data"]["attributes"]["notes"], "Hello, reviewer.")

    def test_a_clean_submit_attaches_creates_and_submits(self):
        fake = FakeSubmitASC()
        out = self.run_main(fake, "--build", BUILD)
        self.assertEqual([(m, p) for m, p, b in fake.writes],
                         [("PATCH", "/v1/appStoreVersions/v1/relationships/build"),
                          ("POST", "/v1/reviewSubmissions"),
                          ("POST", "/v1/reviewSubmissionItems"),
                          ("PATCH", "/v1/reviewSubmissions/new-sub")])
        self.assertIn("DONE", out)

    def test_a_version_waiting_for_review_needs_resubmit(self):
        fake = FakeSubmitASC(ver_state="WAITING_FOR_REVIEW", subs={"s1": "WAITING_FOR_REVIEW"})
        with self.assertRaises(SystemExit):
            self.run_main(fake, "--notes", "Updated notes")
        self.assertEqual(fake.writes, [])

    def test_an_open_submission_in_review_needs_resubmit(self):
        for state in ("WAITING_FOR_REVIEW", "IN_REVIEW", "COMPLETING"):
            with self.subTest(state=state):
                fake = FakeSubmitASC(subs={"s1": state})
                with self.assertRaises(SystemExit):
                    self.run_main(fake)
                self.assertEqual(fake.writes, [])

    def test_resubmit_cancels_the_in_review_submission_and_submits_again(self):
        fake = FakeSubmitASC(ver_state="WAITING_FOR_REVIEW", subs={"s1": "WAITING_FOR_REVIEW"})
        out = self.run_main(fake, "--resubmit")
        paths = [p for m, p, b in fake.writes]
        self.assertLess(paths.index("/v1/reviewSubmissions/s1"), paths.index("/v1/reviewSubmissions"))
        self.assertIn("DONE", out)

    def test_a_submission_not_yet_with_apple_is_replaced_without_resubmit(self):
        for state in ("READY_FOR_REVIEW", "UNRESOLVED_ISSUES"):
            with self.subTest(state=state):
                fake = FakeSubmitASC(subs={"s1": state})
                self.assertIn("DONE", self.run_main(fake))
                self.assertIn("/v1/reviewSubmissions/s1", [p for m, p, b in fake.writes])

    def test_a_refused_cancel_stops_before_a_new_submission(self):
        fake = FakeSubmitASC(subs={"s1": "READY_FOR_REVIEW"}, cancel_status=403, cancel_code="FORBIDDEN_ERROR")
        with self.assertRaises(SystemExit):
            self.run_main(fake)
        self.assertNotIn("/v1/reviewSubmissions", [p for m, p, b in fake.writes])

    def test_an_uncancellable_empty_draft_is_reused(self):
        # Lístkomat 2.8, 2026-12-13: two empty READY_FOR_REVIEW drafts that ASC wouldn't cancel
        # ("Resource is not in cancellable state"): the version goes into the first one.
        fake = FakeSubmitASC(subs={"d1": "READY_FOR_REVIEW", "d2": "READY_FOR_REVIEW"}, cancel_status=409,
                             cancel_code="STATE_ERROR.ENTITY_STATE_INVALID")
        self.assertIn("DONE", self.run_main(fake))
        writes = [(m, p, b) for m, p, b in fake.writes]
        self.assertNotIn(("POST", "/v1/reviewSubmissions"), [(m, p) for m, p, b in writes])
        item = next(b for m, p, b in writes if p == "/v1/reviewSubmissionItems")
        self.assertEqual(item["data"]["relationships"]["reviewSubmission"]["data"]["id"], "d1")
        submit = [p for m, p, b in writes if (b or {}).get("data", {}).get("attributes", {}).get("submitted")]
        self.assertEqual(submit, ["/v1/reviewSubmissions/d1"])

    def test_a_draft_already_holding_the_version_is_reused_without_adding_it(self):
        fake = FakeSubmitASC(subs={"d1": "READY_FOR_REVIEW", "d2": "READY_FOR_REVIEW"}, cancel_status=409,
                             cancel_code="STATE_ERROR", cancel_detail="Resource is not in cancellable state",
                             items={"d2": ["v1"]})
        self.assertIn("DONE", self.run_main(fake))
        self.assertNotIn("/v1/reviewSubmissionItems", [p for m, p, b in fake.writes])
        submit = [p for m, p, b in fake.writes if (b or {}).get("data", {}).get("attributes", {}).get("submitted")]
        self.assertEqual(submit, ["/v1/reviewSubmissions/d2"])

    def test_a_draft_holding_something_else_is_never_submitted(self):
        fake = FakeSubmitASC(subs={"d1": "READY_FOR_REVIEW"}, cancel_status=409,
                             cancel_code="STATE_ERROR.ENTITY_STATE_INVALID", items={"d1": [None]})
        with self.assertRaises(SystemExit):
            self.run_main(fake)
        self.assertFalse([b for m, p, b in fake.writes
                          if (b or {}).get("data", {}).get("attributes", {}).get("submitted")])

    def test_a_non_ios_draft_is_not_reused(self):
        fake = FakeSubmitASC(subs={"d1": "READY_FOR_REVIEW"}, cancel_status=409,
                             cancel_code="STATE_ERROR.ENTITY_STATE_INVALID", platforms={"d1": "MAC_OS"})
        with self.assertRaises(SystemExit):
            self.run_main(fake)
        self.assertNotIn("/v1/reviewSubmissionItems", [p for m, p, b in fake.writes])

    def test_an_uncancellable_submission_after_a_rejection_still_stops(self):
        fake = FakeSubmitASC(subs={"s1": "UNRESOLVED_ISSUES"}, cancel_status=409,
                             cancel_code="STATE_ERROR.ENTITY_STATE_INVALID")
        with self.assertRaises(SystemExit):
            self.run_main(fake)
        self.assertNotIn("/v1/reviewSubmissionItems", [p for m, p, b in fake.writes])

    def test_a_cancel_that_never_lands_stops_before_a_new_submission(self):
        fake = FakeSubmitASC(subs={"s1": "READY_FOR_REVIEW"}, cancel_sticks=False)
        with self.assertRaises(SystemExit):
            self.run_main(fake)
        self.assertNotIn("/v1/reviewSubmissions", [p for m, p, b in fake.writes])

    def test_dry_run_writes_nothing_even_in_review(self):
        fake = FakeSubmitASC(ver_state="WAITING_FOR_REVIEW", subs={"s1": "IN_REVIEW"})
        out = self.run_main(fake, "--dry-run")
        self.assertEqual(fake.writes, [])
        self.assertIn("dry run", out)

    def test_dry_run_says_a_live_version_would_be_refused(self):
        fake = FakeSubmitASC(ver_state="READY_FOR_SALE")
        out = self.run_main(fake, "--dry-run")
        self.assertEqual(fake.writes, [])
        self.assertIn("not editable", out)

    def test_builds_are_looked_up_within_the_version(self):
        sub = self.sub
        seen = []

        def fake(method, path, body=None):
            seen.append(path)
            return 200, {"data": [{"id": "b1", "attributes": {"version": BUILD, "processingState": "VALID"}}]}

        sub.call = fake
        self.assertEqual(sub.valid_build(VERSION, BUILD), ("b1", BUILD))
        self.assertIn(f"filter[preReleaseVersion.version]={VERSION}", seen[0])
        self.assertIn(f"filter[version]={BUILD}", seen[0])

    def test_an_older_versions_build_is_never_attached(self):
        """Lístkomat 2.7, 2026-11-25: the newest VALID build of ANY version (2.6's 14) was attached; Apple said 409."""
        sub = self.sub

        def fake(method, path, body=None):
            if f"filter[preReleaseVersion.version]={VERSION}" in path:
                return 200, {"data": []}            # this version has no processed build yet
            return 200, {"data": [{"id": "old", "attributes": {"version": OLD_BUILD, "processingState": "VALID"}}]}

        sub.call = fake
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            sub.valid_build(VERSION)


class ReleaseShTests(unittest.TestCase):
    """Only release.sh's parse_mode block runs (cut out between its markers), never the pipeline."""

    def mode(self, *args):
        with open(os.path.join(HERE, "release.sh"), encoding="utf-8") as f:
            text = f.read()
        start, end = "# >>> parse_mode", "# <<< parse_mode"
        self.assertEqual((text.count(start), text.count(end)), (1, 1), "parse_mode markers")
        block = text[text.index(start):text.index(end)]
        r = subprocess.run(["bash", "-c", block + '\nparse_mode "$@"; echo "$MODE"', "release-test", *args],
                           capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"})
        return r.returncode, r.stdout.strip()

    def test_modes(self):
        self.assertEqual(self.mode(), (0, "submit"))
        self.assertEqual(self.mode("--no-submit"), (0, "no-submit"))
        self.assertEqual(self.mode("--dry-run"), (0, "dry-run"))
        self.assertEqual(self.mode("--check"), (0, "check"))
        self.assertEqual(self.mode("--help"), (0, "help"))
        self.assertEqual(self.mode("-h"), (0, "help"))

    def test_the_safer_mode_wins_in_either_order(self):
        self.assertEqual(self.mode("--dry-run", "--no-submit"), (0, "dry-run"))
        self.assertEqual(self.mode("--no-submit", "--dry-run"), (0, "dry-run"))
        self.assertEqual(self.mode("--check", "--dry-run"), (0, "check"))
        self.assertEqual(self.mode("--no-submit", "--check"), (0, "check"))

    def test_an_unknown_argument_is_refused(self):
        for arg in ("--dryrun", "--nosubmit", "check", "--force"):
            with self.subTest(arg=arg):
                self.assertEqual(self.mode(arg)[0], 2)

    def test_preflight_runs_before_anything_is_built(self):
        with open(os.path.join(HERE, "release.sh"), encoding="utf-8") as f:
            text = f.read()
        body = text[text.index("# <<< parse_mode"):]
        pre = body.index("scripts/asc_preflight.py")
        for later in ("xcodegen generate", "asc_new_version.py", "xcodebuild", "altool", "asc_submit.py --build"):
            self.assertLess(pre, body.index(later), later)
        self.assertLess(body.index('"$MODE" == check'), body.index("xcodegen generate"))


# --- asc_preflight -----------------------------------------------------------------------------

ANSWERED = {  # a fully answered declaration (ASC's 2026 attribute set), plus the optional nulls
    "advertising": False, "alcoholTobaccoOrDrugUseOrReferences": "NONE", "contests": "NONE",
    "gambling": False, "gamblingSimulated": "NONE", "gunsOrOtherWeapons": "NONE",
    "healthOrWellnessTopics": False, "lootBox": False, "medicalOrTreatmentInformation": "NONE",
    "messagingAndChat": False, "parentalControls": False, "profanityOrCrudeHumor": "NONE",
    "ageAssurance": False, "sexualContentGraphicAndNudity": "NONE", "sexualContentOrNudity": "NONE",
    "horrorOrFearThemes": "NONE", "matureOrSuggestiveThemes": "NONE", "unrestrictedWebAccess": False,
    "userGeneratedContent": False, "violenceCartoonOrFantasy": "NONE", "violenceRealistic": "NONE",
    "violenceRealisticProlongedGraphicOrSadistic": "NONE",
    "socialMedia": False, "datingAndRelationships": False, "sharedLocation": False,
    # optional, null on a normal app
    "socialMediaAgeRestricted": None, "kidsAgeBand": None, "developerAgeRatingInfoUrl": None,
    "ageRatingOverride": None, "ageRatingOverrideV2": None, "koreaAgeRatingOverride": None,
    "gamblingAndContests": None, "seventeenPlus": None, "gracRatingClassificationNumber": None,
}


class FakePreflightASC:
    """App Store Connect for asc_preflight: versions, uploaded builds, appInfos with age ratings, and the
    answer to the agreement probe. Records every call."""

    def __init__(self, versions=((VERSION, "PREPARE_FOR_SUBMISSION"), (OLD_VERSION, "READY_FOR_SALE")),
                 uploaded=((OLD_VERSION, OLD_BUILD),), infos=None, probe=(200, None)):
        self.versions = list(versions)                  # [(versionString, state)], newest first
        self.uploaded = set(uploaded)                   # {(versionString, build)}
        self.infos = infos if infos is not None else [("info-new", "PREPARE_FOR_SUBMISSION", dict(ANSWERED)),
                                                      ("info-live", "READY_FOR_DISTRIBUTION", dict(ANSWERED))]
        self.probe = probe
        self.calls = []

    @property
    def writes(self):
        return [(m, p, b) for m, p, b in self.calls if m != "GET"]

    def __call__(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "GET" and "/appStoreVersions?" in path:
            return 200, {"data": [{"id": f"v-{v}", "attributes": {"versionString": v, "appStoreState": st}}
                                  for v, st in self.versions]}
        if method == "GET" and path.startswith("/v1/builds?"):
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)
            key = (q["filter[preReleaseVersion.version]"][0], q["filter[version]"][0])
            return 200, {"data": [{"id": "b", "attributes": {"version": key[1], "processingState": "VALID"}}]
                         if key in self.uploaded else []}
        if method == "GET" and "/appInfos?" in path:
            return 200, {"data": [{"id": i, "attributes": {"state": st}} for i, st, _ in self.infos]}
        if method == "GET" and path.endswith("/ageRatingDeclaration"):
            info = path.split("/")[3]
            attrs = next(a for i, _, a in self.infos if i == info)
            return 200, {"data": {"id": f"decl-{info}", "type": "ageRatingDeclarations", "attributes": attrs}}
        if method == "PATCH" and path.startswith("/v1/ageRatingDeclarations/"):
            status, payload = self.probe
            return status, payload if payload is not None else {"data": body["data"]}
        raise AssertionError(f"unexpected {method} {path}")


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="asc-preflight-test-")
        self.addCleanup(shutil.rmtree, self.tmp)
        self.pf = load("asc_preflight")
        self.pf.ROOT = self.tmp
        self.pf.PROJECT_YML = os.path.join(self.tmp, "project.yml")
        self.pf.METADATA = os.path.join(self.tmp, "fastlane", "metadata")
        self.pf.KEY_DIR = os.path.join(self.tmp, "keys")
        os.makedirs(self.pf.KEY_DIR)
        for key in ("FNJQ483TF7", "J6LV34D5S8"):
            open(os.path.join(self.pf.KEY_DIR, f"AuthKey_{key}.p8"), "w").close()   # never read: ASC is faked
        self.pf.asc.KEY_PATH = os.path.join(self.pf.KEY_DIR, "AuthKey_J6LV34D5S8.p8")
        self.project(VERSION, BUILD)
        for locale in ("cs", "en-US"):
            self.write(f"fastlane/metadata/{locale}/release_notes.txt", "Fix.")
        self.write(self.pf.REVIEW_NOTES.format(version=VERSION), "Hello, reviewer.")
        patcher = mock.patch.dict(os.environ)          # restored after each test
        patcher.start()
        self.addCleanup(patcher.stop)
        for var in filter(None, (self.pf.SIGNING_KEY_ENV, self.pf.BUILD_ENV,
                                 self.pf.SIGNING_OPT_OUT and self.pf.SIGNING_OPT_OUT[0])):
            os.environ.pop(var, None)

    def write(self, rel, text):
        path = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def project(self, version, build):
        self.write("project.yml", f'settings:\n  base:\n    MARKETING_VERSION: "{version}"\n'
                                  f'    CURRENT_PROJECT_VERSION: "{build}"\n')

    def run_main(self, fake, *args):
        self.pf.asc.call = fake
        argv, sys.argv = sys.argv, ["asc_preflight.py", *args]
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as stop:
                self.pf.main()
        finally:
            sys.argv = argv
        return stop.exception.code, out.getvalue()

    def line(self, out, check):
        return next((l for l in out.splitlines() if l[2:].startswith(check)), "")

    def test_the_happy_path_passes_with_one_write(self):
        fake = FakePreflightASC()
        code, out = self.run_main(fake)
        self.assertEqual(code, 0, out)
        self.assertIn("0 fatal", out)
        self.assertNotIn("✗", out)
        self.assertEqual(len(fake.writes), 1)

    def test_help_prints_usage_and_makes_no_call(self):
        fake = FakePreflightASC()
        self.pf.asc.call = fake
        argv, sys.argv = sys.argv, ["asc_preflight.py", "--help"]
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                self.pf.main()
        finally:
            sys.argv = argv
        self.assertIn("Usage:", out.getvalue())
        self.assertEqual(fake.calls, [])

    def test_an_unknown_flag_exits_2_before_any_call(self):
        for args in (["--dry-run"], ["--chek"], ["--build"], ["--build", "--help"], [BUILD]):
            with self.subTest(args=args):
                fake = FakePreflightASC()
                code, _ = self.run_main(fake, *args)
                self.assertEqual((code, fake.calls), (2, []))

    def test_a_missing_agreement_is_fatal(self):
        fake = FakePreflightASC(probe=(403, {"errors": [{"status": "403", "code": self.pf.AGREEMENT_CODE,
                                                         "title": "A required agreement is missing or has expired."}]}))
        code, out = self.run_main(fake)
        self.assertEqual(code, 1)
        self.assertIn("✗", self.line(out, "agreements"))
        self.assertIn("accept the updated agreement", self.line(out, "agreements"))

    def test_the_probe_sends_exactly_the_current_value_back(self):
        for value in (False, True):
            with self.subTest(advertising=value):
                answers = dict(ANSWERED, advertising=value)
                fake = FakePreflightASC(infos=[("info-new", "PREPARE_FOR_SUBMISSION", answers)])
                self.assertEqual(self.run_main(fake)[0], 0)
                [(method, path, body)] = fake.writes
                self.assertEqual((method, path), ("PATCH", "/v1/ageRatingDeclarations/decl-info-new"))
                self.assertEqual(body, {"data": {"type": "ageRatingDeclarations", "id": "decl-info-new",
                                                 "attributes": {"advertising": value}}})

    def test_the_probe_skips_a_null_answer(self):
        answers = dict(ANSWERED, advertising=None)
        fake = FakePreflightASC(infos=[("info-new", "PREPARE_FOR_SUBMISSION", answers)])
        self.run_main(fake)
        [(_, _, body)] = fake.writes
        self.assertEqual(body["data"]["attributes"], {"gambling": False})

    def test_the_probe_prefers_the_editable_appinfo_and_never_touches_one_with_apple(self):
        fake = FakePreflightASC(infos=[("info-review", "WAITING_FOR_REVIEW", dict(ANSWERED)),
                                       ("info-live", "READY_FOR_DISTRIBUTION", dict(ANSWERED)),
                                       ("info-new", "PREPARE_FOR_SUBMISSION", dict(ANSWERED))])
        self.run_main(fake)
        self.assertEqual([p for m, p, b in fake.writes], ["/v1/ageRatingDeclarations/decl-info-new"])
        fake = FakePreflightASC(infos=[("info-review", "WAITING_FOR_REVIEW", dict(ANSWERED)),
                                       ("info-live", "READY_FOR_DISTRIBUTION", dict(ANSWERED))])
        self.run_main(fake)
        self.assertEqual([p for m, p, b in fake.writes], ["/v1/ageRatingDeclarations/decl-info-live"])
        fake = FakePreflightASC(infos=[("info-review", "WAITING_FOR_REVIEW", dict(ANSWERED))])
        _, out = self.run_main(fake)
        self.assertEqual(fake.writes, [])
        self.assertIn("!", self.line(out, "agreements"))

    def test_any_other_probe_failure_is_fatal(self):
        for status, code in ((401, "NOT_AUTHORIZED"), (403, "FORBIDDEN_ERROR"), (409, "ENTITY_ERROR"),
                             (500, "UNEXPECTED_ERROR")):
            with self.subTest(status=status):
                fake = FakePreflightASC(probe=(status, {"errors": [{"code": code, "detail": "no"}]}))
                rc, out = self.run_main(fake)
                self.assertEqual(rc, 1)
                self.assertIn(code, self.line(out, "agreements"))

    def test_a_409_from_the_live_appinfo_is_only_a_warning(self):
        fake = FakePreflightASC(infos=[("info-live", "READY_FOR_DISTRIBUTION", dict(ANSWERED))],
                                probe=(409, {"errors": [{"code": "STATE_ERROR", "detail": "not editable"}]}))
        rc, out = self.run_main(fake)
        self.assertEqual(rc, 0, out)
        self.assertIn("!", self.line(out, "agreements"))

    def test_unanswered_new_questions_are_fatal(self):
        answers = dict(ANSWERED, socialMedia=None, datingAndRelationships=None, sharedLocation=None)
        fake = FakePreflightASC(infos=[("info-new", "PREPARE_FOR_SUBMISSION", answers),
                                       ("info-live", "READY_FOR_DISTRIBUTION", dict(ANSWERED))])
        code, out = self.run_main(fake)
        self.assertEqual(code, 1)
        line = self.line(out, "age rating")
        self.assertIn("✗", line)
        for name in ("socialMedia", "datingAndRelationships", "sharedLocation"):
            self.assertIn(name, line)
        self.assertIn("App Information -> Age Rating", line)
        self.assertTrue(all(b["data"]["attributes"] == {"advertising": False} for m, p, b in fake.writes))

    def test_the_live_appinfo_is_fatal_when_it_is_the_only_one(self):
        fake = FakePreflightASC(infos=[("info-live", "READY_FOR_DISTRIBUTION", dict(ANSWERED, socialMedia=None))])
        code, out = self.run_main(fake)
        self.assertEqual(code, 1)
        self.assertIn("✗ age rating   READY_FOR_DISTRIBUTION appInfo: unanswered socialMedia", out)

    def test_stale_nulls_on_a_superseded_live_appinfo_are_only_a_warning(self):
        """Lístkomat, 2026-11-25: answered on 2.7's appInfo (in review), still null on the live one."""
        for newer in ("PREPARE_FOR_SUBMISSION", "WAITING_FOR_REVIEW"):
            with self.subTest(newer=newer):
                fake = FakePreflightASC(infos=[("info-new", newer, dict(ANSWERED)),
                                               ("info-live", "READY_FOR_DISTRIBUTION",
                                                dict(ANSWERED, socialMedia=None, sharedLocation=None))])
                code, out = self.run_main(fake)
                self.assertEqual(code, 0, out)
                self.assertIn(f"✓ age rating   {newer} appInfo: every question answered", out)
                self.assertIn("! age rating   READY_FOR_DISTRIBUTION appInfo: unanswered sharedLocation, socialMedia",
                              out)

    def test_nulls_on_the_newer_appinfo_are_fatal_in_review_too(self):
        fake = FakePreflightASC(infos=[("info-review", "WAITING_FOR_REVIEW", dict(ANSWERED, socialMedia=None)),
                                       ("info-live", "READY_FOR_DISTRIBUTION", dict(ANSWERED))])
        code, out = self.run_main(fake)
        self.assertEqual(code, 1)
        self.assertIn("✗ age rating   WAITING_FOR_REVIEW appInfo: unanswered socialMedia", out)

    def test_optional_nulls_are_ignored(self):
        fake = FakePreflightASC()           # ANSWERED carries every optional attribute as null
        code, out = self.run_main(fake)
        self.assertEqual(code, 0, out)
        self.assertIn("✓", self.line(out, "age rating"))

    def test_social_media_age_restriction_is_required_once_social_media_is_yes(self):
        fake = FakePreflightASC(infos=[("info-new", "PREPARE_FOR_SUBMISSION", dict(ANSWERED, socialMedia=True))])
        code, out = self.run_main(fake)
        self.assertEqual(code, 1)
        self.assertIn("socialMediaAgeRestricted", self.line(out, "age rating"))

    def test_a_missing_signing_key_is_fatal(self):
        os.remove(os.path.join(self.pf.KEY_DIR, "AuthKey_FNJQ483TF7.p8"))
        code, out = self.run_main(FakePreflightASC())
        self.assertEqual(code, 1)
        self.assertIn("✗", self.line(out, "signing key"))
        self.assertIn("FNJQ483TF7", self.line(out, "signing key"))

    def test_the_signing_key_follows_release_shs_variable(self):
        os.environ[self.pf.SIGNING_KEY_ENV] = "OTHERKEY01"
        code, out = self.run_main(FakePreflightASC())
        self.assertEqual(code, 1)
        self.assertIn("AuthKey_OTHERKEY01.p8", self.line(out, "signing key"))

    def test_signing_without_the_key_is_only_a_warning(self):
        if not self.pf.SIGNING_OPT_OUT:
            self.skipTest("this app's release.sh always signs with the key")
        os.remove(os.path.join(self.pf.KEY_DIR, "AuthKey_FNJQ483TF7.p8"))
        var, value = self.pf.SIGNING_OPT_OUT
        os.environ[var] = value
        code, out = self.run_main(FakePreflightASC())
        self.assertEqual(code, 0, out)
        self.assertIn("!", self.line(out, "signing key"))

    def test_a_missing_api_key_is_fatal_and_nothing_is_called(self):
        os.remove(self.pf.asc.KEY_PATH)
        fake = FakePreflightASC()
        code, out = self.run_main(fake)
        self.assertEqual((code, fake.calls), (1, []))
        self.assertIn("✗", self.line(out, "api key"))

    def test_a_version_already_with_apple_is_not_bumped(self):
        for state in ("WAITING_FOR_REVIEW", "IN_REVIEW", "PENDING_DEVELOPER_RELEASE", "READY_FOR_SALE"):
            with self.subTest(state=state):
                fake = FakePreflightASC(versions=[(VERSION, state), (OLD_VERSION, "READY_FOR_SALE")])
                code, out = self.run_main(fake)
                self.assertEqual(code, 1)
                self.assertIn("bump", self.line(out, "version"))

    def test_a_new_version_while_another_is_in_flight_is_fatal(self):
        self.project(NEXT_VERSION, "1")
        self.write(self.pf.REVIEW_NOTES.format(version=NEXT_VERSION), "Hi.")
        fake = FakePreflightASC(versions=[(VERSION, "WAITING_FOR_REVIEW"), (OLD_VERSION, "READY_FOR_SALE")])
        code, out = self.run_main(fake)
        self.assertEqual(code, 1)
        self.assertIn("one version in flight", self.line(out, "version"))

    def test_a_new_version_after_a_release_passes(self):
        self.project(NEXT_VERSION, "1")
        self.write(self.pf.REVIEW_NOTES.format(version=NEXT_VERSION), "Hi.")
        fake = FakePreflightASC(versions=[(VERSION, "READY_FOR_SALE"), (OLD_VERSION, "REPLACED_WITH_NEW_VERSION")],
                                infos=[("info-live", "READY_FOR_DISTRIBUTION", dict(ANSWERED))])
        code, out = self.run_main(fake)
        self.assertEqual(code, 0, out)
        self.assertIn("will be created", self.line(out, "version"))

    def test_a_version_older_than_the_live_one_is_fatal(self):
        self.project(OLDER_VERSION, "1")
        fake = FakePreflightASC(versions=[(VERSION, "READY_FOR_SALE")])
        code, out = self.run_main(fake)
        self.assertEqual(code, 1)
        self.assertIn("✗", self.line(out, "version"))

    def test_a_build_already_uploaded_for_the_version_is_fatal(self):
        fake = FakePreflightASC(uploaded={(VERSION, BUILD)})
        code, out = self.run_main(fake, "--build", BUILD)
        self.assertEqual(code, 1)
        self.assertIn("already uploaded", self.line(out, "build"))

    def test_the_build_lookup_is_within_the_version(self):
        fake = FakePreflightASC(uploaded={(OLD_VERSION, BUILD)})     # same number, another version
        code, out = self.run_main(fake, "--build", BUILD)
        self.assertEqual(code, 0, out)
        self.assertIn("not uploaded", self.line(out, "build"))

    def test_empty_whats_new_is_fatal(self):
        self.write("fastlane/metadata/en-US/release_notes.txt", "  \n")
        os.remove(os.path.join(self.tmp, "fastlane/metadata/cs/release_notes.txt"))
        code, out = self.run_main(FakePreflightASC())
        self.assertEqual(code, 1)
        self.assertIn("cs (no file), en-US (empty)", self.line(out, "what's new"))

    def test_whats_new_is_not_needed_before_the_first_release(self):
        os.remove(os.path.join(self.tmp, "fastlane/metadata/cs/release_notes.txt"))
        fake = FakePreflightASC(versions=[(VERSION, "PREPARE_FOR_SUBMISSION")])
        code, out = self.run_main(fake)
        self.assertEqual(code, 0, out)

    def test_missing_review_notes_are_only_a_warning(self):
        os.remove(os.path.join(self.tmp, self.pf.REVIEW_NOTES.format(version=VERSION)))
        code, out = self.run_main(FakePreflightASC())
        self.assertEqual(code, 0, out)
        self.assertIn("!", self.line(out, "review notes"))
        self.assertIn("1 warning", out)

    def test_every_blocker_is_reported_at_once(self):
        os.remove(os.path.join(self.pf.KEY_DIR, "AuthKey_FNJQ483TF7.p8"))
        self.write("fastlane/metadata/cs/release_notes.txt", "")
        fake = FakePreflightASC(versions=[(VERSION, "WAITING_FOR_REVIEW"), (OLD_VERSION, "READY_FOR_SALE")],
                                uploaded={(VERSION, BUILD)},
                                infos=[("info-new", "PREPARE_FOR_SUBMISSION", dict(ANSWERED, socialMedia=None))],
                                probe=(403, {"errors": [{"code": self.pf.AGREEMENT_CODE}]}))
        code, out = self.run_main(fake, "--build", BUILD)
        self.assertEqual(code, 1)
        for check in ("signing key", "version", "build", "age rating", "agreements", "what's new"):
            self.assertIn("✗", self.line(out, check), check)
        self.assertIn("6 fatal", out)

    def test_an_unreachable_store_is_one_fatal_line(self):
        def offline(method, path, body=None):
            raise OSError("nodename nor servname provided")
        code, out = self.run_main(offline)
        self.assertEqual(code, 1)
        self.assertIn("unreachable", self.line(out, "connect"))
        self.assertNotIn("Traceback", out)


class NewVersionTests(unittest.TestCase):
    """asc_new_version: product-page copy (name + subtitle) and new locales (2.8 adds en-GB)."""

    def setUp(self):
        self.nv = load("asc_new_version")
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.nv.ROOT = self.tmp
        self.calls = []

    def write(self, locale, **files):
        d = os.path.join(self.tmp, "fastlane", "metadata", locale)
        os.makedirs(d, exist_ok=True)
        for name, text in files.items():
            with open(os.path.join(d, f"{name}.txt"), "w") as f:
                f.write(text)

    def run_quiet(self, fn, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            fn(*args)
        return out.getvalue()

    def fake_asc(self, app_info_locales, patch_status=200, version_locales=("cs",)):
        """One editable appInfo holding `app_info_locales` ({locale: attributes})."""
        def call(method, path, body=None):
            self.calls.append((method, path, body))
            if method == "GET" and path.startswith(f"/v1/apps/{self.nv.asc.APP_ID}/appInfos"):
                return 200, {"data": [{"id": "live", "attributes": {"appStoreState": "READY_FOR_SALE"}},
                                      {"id": "next", "attributes": {"appStoreState": "PREPARE_FOR_SUBMISSION"}}]}
            if method == "GET" and path.startswith("/v1/appInfos/next/appInfoLocalizations"):
                return 200, {"data": [{"id": f"ail-{loc}", "attributes": {"locale": loc, **attrs}}
                                      for loc, attrs in app_info_locales.items()]}
            if method == "GET" and "/appStoreVersionLocalizations" in path:
                return 200, {"data": [{"id": f"avl-{loc}", "attributes": {"locale": loc}}
                                      for loc in version_locales]}
            if method == "PATCH" and path.startswith("/v1/appInfoLocalizations/"):
                return patch_status, {"errors": [{"detail": "name taken"}]} if patch_status >= 400 else {}
            if method in ("PATCH", "POST"):
                return 201, {"data": {"id": "new"}}
            raise AssertionError(f"unexpected call {method} {path}")
        self.nv.asc.call = call

    def writes(self):
        return [(m, p, b) for m, p, b in self.calls if m in ("PATCH", "POST")]

    META = {"cs": {"name": "Lístkomat: SMS jízdenky MHD", "subtitle": "Lístek bez registrace, offline",
                   "whatsNew": "x"},
            "en-GB": {"name": "Lístkomat: SMS transit tickets", "subtitle": "Prague, Brno & more, no signup",
                      "whatsNew": "y"}}

    def test_name_is_read_and_capped_at_30(self):
        self.write("cs", release_notes="x", name="Lístkomat: SMS jízdenky MHD")
        self.assertEqual(self.nv.metadata()["cs"]["name"], "Lístkomat: SMS jízdenky MHD")
        self.write("cs", release_notes="x", name="L" * 31)
        with self.assertRaises(SystemExit):
            self.run_quiet(self.nv.metadata)

    def test_store_urls_are_read_per_locale(self):
        self.write("en-GB", release_notes="x", name="N", support_url="https://s.example/",
                   marketing_url="https://m.example/", privacy_url="https://p.example/privacy.html")
        meta = self.nv.metadata()["en-GB"]
        self.assertEqual((meta["supportUrl"], meta["marketingUrl"], meta["privacyPolicyUrl"]),
                         ("https://s.example/", "https://m.example/", "https://p.example/privacy.html"))

    def test_a_new_locale_gets_its_privacy_url_with_the_name(self):
        self.fake_asc({"cs": {"name": "Lístkomat"}})
        info_id, existing = self.nv.editable_app_info(False)
        meta = {"en-GB": {"name": "N", "privacyPolicyUrl": "https://p.example/privacy.html", "whatsNew": "y"}}
        self.run_quiet_ret(self.nv.create_product_page_locales, info_id, existing, meta, False)
        self.assertEqual(self.writes()[0][2]["data"]["attributes"],
                         {"locale": "en-GB", "name": "N", "privacyPolicyUrl": "https://p.example/privacy.html"})

    def test_a_locale_missing_on_the_appinfo_is_created_with_name_and_subtitle(self):
        self.fake_asc({"cs": {"name": "Lístkomat", "subtitle": "SMS jízdenky bez registrace"}})
        info_id, existing = self.nv.editable_app_info(False)
        on_page = self.run_quiet_ret(self.nv.create_product_page_locales, info_id, existing, self.META, False)
        self.assertEqual(on_page, {"cs", "en-GB"})
        method, path, body = self.writes()[0]
        self.assertEqual((method, path), ("POST", "/v1/appInfoLocalizations"))
        self.assertEqual(body["data"]["attributes"], {"locale": "en-GB", "name": "Lístkomat: SMS transit tickets",
                                                      "subtitle": "Prague, Brno & more, no signup"})
        self.assertEqual(body["data"]["relationships"]["appInfo"]["data"], {"type": "appInfos", "id": "next"})
        self.assertEqual(len(self.writes()), 1)   # cs is phase 3's business

    def test_existing_locales_get_their_name_and_subtitle_in_phase_three(self):
        self.fake_asc({"cs": {"name": "Lístkomat", "subtitle": "SMS jízdenky bez registrace"}})
        _, existing = self.nv.editable_app_info(False)
        refused = self.run_quiet_ret(self.nv.set_product_page_copy, existing, self.META, False)
        self.assertEqual(refused, [])
        self.assertEqual(self.writes()[0][0:2], ("PATCH", "/v1/appInfoLocalizations/ail-cs"))
        self.assertEqual(self.writes()[0][2]["data"]["attributes"],
                         {"name": "Lístkomat: SMS jízdenky MHD", "subtitle": "Lístek bez registrace, offline"})

    def test_a_refused_name_only_warns(self):
        self.fake_asc({"cs": {"name": "Lístkomat"}}, patch_status=409)
        _, existing = self.nv.editable_app_info(False)
        refused = self.run_quiet_ret(self.nv.set_product_page_copy, existing, self.META, False)
        self.assertEqual(refused, ["cs"])

    def test_a_new_locale_without_a_name_stops(self):
        self.fake_asc({"cs": {"name": "Lístkomat"}})
        info_id, existing = self.nv.editable_app_info(False)
        with self.assertRaises(SystemExit):
            self.run_quiet(self.nv.create_product_page_locales, info_id, existing, {"en-GB": {"subtitle": "x"}}, False)
        self.assertFalse(self.writes())

    def test_a_dry_run_writes_nothing(self):
        self.fake_asc({"cs": {"name": "Lístkomat"}})
        info_id, existing = self.nv.editable_app_info(False)
        meta = {"cs": {"name": "New", "whatsNew": "x"}, "en-GB": {"name": "New", "whatsNew": "y"}}
        on_page = self.run_quiet_ret(self.nv.create_product_page_locales, info_id, existing, meta, True)
        self.run_quiet(self.nv.set_version_copy, "v", meta, True, on_page)
        self.run_quiet(self.nv.set_product_page_copy, existing, meta, True)
        self.assertFalse(self.writes())

    def test_the_version_never_gets_a_locale_the_product_page_lacks(self):
        self.fake_asc({"cs": {"name": "Lístkomat"}})
        self.run_quiet(self.nv.set_version_copy, "v", self.META, False, None)        # nothing editable (--force)
        self.run_quiet(self.nv.set_version_copy, "v", self.META, False, {"cs"})      # en-GB not on the page
        self.assertFalse([w for w in self.writes() if w[0] == "POST"])
        self.calls.clear()
        self.run_quiet(self.nv.set_version_copy, "v", self.META, False, {"cs", "en-GB"})
        posts = [w for w in self.writes() if w[0] == "POST"]
        self.assertEqual([p[2]["data"]["attributes"]["locale"] for p in posts], ["en-GB"])

    def test_with_nothing_editable_the_live_pages_locales_gate_the_version(self):
        seen = {}
        self.nv.editable_app_info = lambda force: (None, None)
        self.nv.live_page_locales = lambda: {"cs", "en-US"}
        self.nv.set_version_copy = lambda ver_id, meta, dry, on_page: seen.update(on_page=on_page)
        self.nv.find_version = lambda v: {"id": "v", "attributes": {"appStoreState": "PREPARE_FOR_SUBMISSION"}}
        self.nv.marketing_version = lambda: "2.9"
        self.nv.metadata = lambda: {"cs": {"whatsNew": "x"}}
        with mock.patch.object(sys, "argv", ["asc_new_version.py"]):
            self.run_quiet(self.nv.main)
        self.assertEqual(seen["on_page"], {"cs", "en-US"})

    def test_phases_run_create_then_version_then_product_page(self):
        order = []
        self.nv.editable_app_info = lambda force: ("next", {})
        self.nv.create_product_page_locales = lambda *a: order.append("create") or {"cs"}
        self.nv.set_version_copy = lambda *a: order.append("version")
        self.nv.set_product_page_copy = lambda *a: order.append("product_page") or ["cs"]
        self.nv.find_version = lambda v: {"id": "v", "attributes": {"appStoreState": "PREPARE_FOR_SUBMISSION"}}
        self.nv.marketing_version = lambda: "2.8"
        self.nv.metadata = lambda: {"cs": {"whatsNew": "x"}}
        with mock.patch.object(sys, "argv", ["asc_new_version.py"]):
            out = self.run_quiet(self.nv.main)          # a refused product page doesn't exit
        self.assertEqual(order, ["create", "version", "product_page"])
        self.assertIn("NOT updated for cs", out)

    def run_quiet_ret(self, fn, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            return fn(*args)

class ScreenshotSetTests(unittest.TestCase):
    """asc_screenshots.repo_sets: every locale must carry the same shots (cs and en tell one story)."""

    def setUp(self):
        self.sh = load("asc_screenshots")
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.sh.SHOTS = self.tmp

    def png(self, locale, name):
        import struct, zlib
        d = os.path.join(self.tmp, locale)
        os.makedirs(d, exist_ok=True)
        ihdr = struct.pack(">IIBBBBB", 1290, 2796, 8, 2, 0, 0, 0)
        chunk = lambda t, b: struct.pack(">I", len(b)) + t + b + struct.pack(">I", zlib.crc32(t + b))
        with open(os.path.join(d, name), "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IEND", b""))

    def test_matching_sets_pass_and_en_gb_shares_en_us(self):
        for loc in ("cs", "en-US"):
            for n in ("01-a.png", "02-b.png"):
                self.png(loc, n)
        sets = self.sh.repo_sets()
        self.assertEqual(sorted(sets), ["cs", "en-GB", "en-US"])
        self.assertEqual([r[0] for r in sets["en-GB"]], ["01-a.png", "02-b.png"])

    def test_a_locale_missing_a_shot_is_refused(self):
        for n in ("01-a.png", "02-b.png"):
            self.png("cs", n)
        self.png("en-US", "01-a.png")
        with self.assertRaises(SystemExit):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.sh.repo_sets()


class ScreenshotSlotTests(unittest.TestCase):
    """asc_screenshots.sync_slot: the required medium-display slot, and the stale 6.7" set from 2.7."""

    def setUp(self):
        self.sh = load("asc_screenshots")
        self.calls, self.uploaded = [], {}
        self.refuse_67 = False          # False, or the HTTP status ASC answers the 67 reservation with

    def rows(self):
        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (1290, 2796), (86, 196, 207)).save(buf, format="PNG")
        data = buf.getvalue()
        return [("01-a.png", data, "x"), ("02-b.png", data, "y")]

    def fake(self, method, path, body=None):
        self.calls.append((method, path))
        if method == "POST" and path == "/v1/appScreenshotSets":
            t = body["data"]["attributes"]["screenshotDisplayType"]
            return 201, {"data": {"id": f"set-{t}"}}
        if method == "POST" and path == "/v1/appScreenshots":
            set_id = body["data"]["relationships"]["appScreenshotSet"]["data"]["id"]
            if self.refuse_67 is not False and set_id == "set-APP_IPHONE_67":
                return self.refuse_67, {"errors": [{"detail": "display type not allowed"}]}
            n = len(self.uploaded.setdefault(set_id, []))
            self.uploaded[set_id].append(f"{set_id}-{n}")
            return 201, {"data": {"id": f"{set_id}-{n}", "attributes": {"uploadOperations": []}}}
        if method == "GET" and path.endswith("/appScreenshots"):
            set_id = path.split("/")[3]
            return 200, {"data": [{"id": i, "attributes": {"assetDeliveryState": {"state": "COMPLETE"},
                                                           "sourceFileChecksum": "old"}}
                                  for i in self.uploaded.get(set_id, ["stale-1"] if "67" in set_id else [])]}
        if method in ("PATCH", "DELETE"):
            return 200, {}
        raise AssertionError(f"unexpected {method} {path}")

    def sync(self, shot_sets, display_type, size, required):
        self.sh.asc.call = self.fake
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.sh.sync_slot("cs", "loc", shot_sets, display_type, self.sh.for_slot(self.rows(), size),
                              required, False)
        return out.getvalue()

    def test_files_are_fitted_to_the_medium_slot(self):
        from PIL import Image
        rows = self.sh.for_slot(self.rows(), (1206, 2622))
        self.assertEqual(Image.open(io.BytesIO(rows[0][1])).size, (1206, 2622))
        self.assertEqual(self.sh.for_slot(self.rows(), (1290, 2796))[0][1], self.rows()[0][1])

    def test_the_required_slot_is_created_and_filled(self):
        self.sync([], "APP_IPHONE_61", (1206, 2622), True)
        self.assertIn(("POST", "/v1/appScreenshotSets"), self.calls)
        self.assertEqual(len(self.uploaded["set-APP_IPHONE_61"]), 2)

    def test_no_67_set_means_nothing_to_do(self):
        out = self.sync([], "APP_IPHONE_67", (1290, 2796), False)
        self.assertEqual(self.calls, [])
        self.assertIn("nothing stale", out)

    def test_the_stale_67_set_is_replaced(self):
        sets = [{"id": "set-APP_IPHONE_67", "attributes": {"screenshotDisplayType": "APP_IPHONE_67"}}]
        self.sync(sets, "APP_IPHONE_67", (1290, 2796), False)
        self.assertIn(("DELETE", "/v1/appScreenshots/stale-1"), self.calls)
        self.assertEqual(len(self.uploaded["set-APP_IPHONE_67"]), 2)

    def test_a_refused_67_slot_deletes_the_stale_set_whole(self):
        self.refuse_67 = 409
        sets = [{"id": "set-APP_IPHONE_67", "attributes": {"screenshotDisplayType": "APP_IPHONE_67"}}]
        out = self.sync(sets, "APP_IPHONE_67", (1290, 2796), False)
        self.assertIn(("DELETE", "/v1/appScreenshotSets/set-APP_IPHONE_67"), self.calls)
        # the old shots were never deleted one by one: the probe reservation came first
        self.assertNotIn(("DELETE", "/v1/appScreenshots/stale-1"), self.calls)
        self.assertIn("stale set deleted", out)

    def test_a_transient_error_on_the_67_slot_stops_without_deleting(self):
        for status in (503, 429, 401, 0):
            self.calls.clear()
            self.refuse_67 = status
            sets = [{"id": "set-APP_IPHONE_67", "attributes": {"screenshotDisplayType": "APP_IPHONE_67"}}]
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                self.sync(sets, "APP_IPHONE_67", (1290, 2796), False)
            self.assertFalse([c for c in self.calls if c[0] == "DELETE"], status)

    def test_the_medium_slot_is_covered_not_padded(self):
        from PIL import Image
        src = Image.new("RGB", (1290, 2796), (255, 255, 255))
        src.paste((200, 0, 0), (1, 2756, 1290, 2796))      # red bottom stripe; bottom-left pixel stays white
        buf = io.BytesIO()
        src.save(buf, format="PNG")
        out = Image.open(io.BytesIO(self.sh.fitted(buf.getvalue(), (1206, 2622)))).convert("RGB")
        self.assertEqual(out.size, (1206, 2622))
        r, g, b = out.getpixel((603, 2621))
        self.assertGreater(r, 150)
        self.assertLess(g, 60)

    def test_a_refused_required_slot_stops(self):
        self.sh.asc.call = lambda m, p, b=None: (409, {"errors": [{"detail": "no"}]}) if m == "POST" and p == "/v1/appScreenshots" else self.fake(m, p, b)
        with self.assertRaises(SystemExit), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.sh.sync_slot("cs", "loc", [], "APP_IPHONE_61", self.sh.for_slot(self.rows(), (1206, 2622)), True, False)


if __name__ == "__main__":
    unittest.main()
