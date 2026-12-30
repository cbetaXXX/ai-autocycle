"""Tests for strict JSON, configuration, and router validation."""

import unittest

import helpers  # noqa: F401

from orchestrator.schemas import (
    ReviewerDecision,
    RouterDecision,
    SchemaError,
    parse_json_object,
    validate_config,
    validate_rejected,
    validate_reviewer,
    validate_router,
    validate_state,
)


def config_data():
    return {
        "models": {"router": "router-model"},
        "routes": {"executor": "executor-model", "reviewer": "reviewer-model"},
        "limits": {"max_again": 3, "max_denied": 2},
        "dependencies": {"approved": ["approved-package"]},
        "gates": {"audio_domain": {"enabled": False, "markers": []}},
        "timeout_seconds": 1800,
        "opencode_bin": "opencode",
        "worktree": {"base_ref": "HEAD", "path": None, "branch": None},
        "state_dir": ".speckit-orchestrator",
    }


def router_data():
    return {
        "executor": "executor",
        "reviewer": "reviewer",
        "gate": [["python", "-m", "unittest"]],
        "scope_files": ["src/**/*.py", "tests/test_example.py"],
        "max_again": 2,
        "max_denied": 1,
    }


def state_data():
    return {
        "schema_version": 1,
        "run_id": "20261230-120000-abcd",
        "mode": "run",
        "status": "running",
        "started_at": "2026-12-30T12:00:00Z",
        "updated_at": "2026-12-30T12:01:00+00:00",
        "finished_at": None,
        "repo_root": "/repo",
        "worktree_path": "/worktree",
        "branch": "speckit-orchestrator/test",
        "tasks_path": "/repo/tasks.md",
        "config_path": "/repo/config.json",
        "constitution_path": "/repo/constitution.md",
        "stop_file": "/repo/STOP",
        "run_options": {
            "max_tasks": 2,
            "timeout_seconds": 1800,
            "max_again": 3,
            "max_denied": 2,
        },
        "current_task_id": "T001",
        "exit_code": None,
        "error": None,
        "tasks": {
            "T001": {
                "task_id": "T001",
                "line_number": 1,
                "title": "Implement T001",
                "status": "running",
                "again_count": 0,
                "denied_count": 0,
                "max_again": 2,
                "max_denied": 1,
                "baseline_commit": "a" * 40,
                "last_commit": None,
                "history": [
                    {
                        "timestamp": "2026-12-30T12:00:30Z",
                        "event": "router_selected",
                        "verdict": None,
                        "reason": "Router selected a route",
                    }
                ],
            }
        },
    }


def rejected_data():
    return [
        {
            "task_id": "T001",
            "verdict": "denied",
            "reason": "gate_failed",
            "again_count": 0,
            "denied_count": 1,
            "timestamp": "2026-12-30T12:02:00Z",
            "diff": "",
            "gate_log": "gate command failed",
            "last_prompt": "",
        }
    ]


class SchemaTestCase(unittest.TestCase):
    def assert_schema_error(self, callable_, path):
        with self.assertRaises(SchemaError) as caught:
            callable_()
        self.assertEqual(caught.exception.path, path)
        self.assertIn(path, str(caught.exception))


class JsonTests(SchemaTestCase):
    def test_parses_only_a_raw_json_object(self):
        self.assertEqual(parse_json_object(' \n {"ok": true, "nested": {"n": 1}} '), {"ok": True, "nested": {"n": 1}})

    def test_rejects_non_objects_wrappers_invalid_json_and_non_finite_numbers(self):
        invalid = (
            "[1, 2]",
            '"text"',
            "```json\n{\"ok\": true}\n```",
            'prefix {"ok": true}',
            '{"ok": true} suffix',
            '{"ok": NaN}',
            '{"nested": {"value": Infinity}}',
            '{"value": -Infinity}',
            '{"unterminated": ',
        )
        for text in invalid:
            with self.subTest(text=text):
                self.assert_schema_error(lambda text=text: parse_json_object(text), "$")

    def test_schema_error_exposes_its_field_path(self):
        error = SchemaError("models.router", "must not be empty")
        self.assertEqual(error.path, "models.router")
        self.assertIn("models.router", str(error))


class ConfigTests(SchemaTestCase):
    def test_valid_complete_config_is_returned_as_config(self):
        config = validate_config(config_data())
        self.assertEqual(config.models.router, "router-model")
        self.assertEqual(config.routes["executor"], "executor-model")
        self.assertEqual(config.limits.max_again, 3)
        self.assertEqual(config.dependencies.approved, ["approved-package"])
        self.assertFalse(config.gates.audio_domain.enabled)
        self.assertEqual(config.timeout_seconds, 1800)
        self.assertEqual(config.worktree.base_ref, "HEAD")

    def test_optional_sections_and_values_receive_defaults(self):
        data = config_data()
        for key in (
            "dependencies",
            "gates",
            "timeout_seconds",
            "opencode_bin",
            "worktree",
            "state_dir",
        ):
            del data[key]

        config = validate_config(data)

        self.assertEqual(config.dependencies.approved, [])
        self.assertFalse(config.gates.audio_domain.enabled)
        self.assertEqual(config.gates.audio_domain.markers, [])
        self.assertEqual(config.timeout_seconds, 1800)
        self.assertEqual(config.opencode_bin, "opencode")
        self.assertEqual(config.worktree.base_ref, "HEAD")
        self.assertIsNone(config.worktree.path)
        self.assertIsNone(config.worktree.branch)
        self.assertEqual(config.state_dir, ".speckit-orchestrator")

    def test_empty_optional_objects_receive_nested_defaults(self):
        data = config_data()
        data["dependencies"] = {}
        data["gates"] = {"audio_domain": {}}
        data["worktree"] = {}

        config = validate_config(data)

        self.assertEqual(config.dependencies.approved, [])
        self.assertFalse(config.gates.audio_domain.enabled)
        self.assertEqual(config.gates.audio_domain.markers, [])
        self.assertEqual(config.worktree.base_ref, "HEAD")

    def test_enabled_audio_gate_accepts_nonempty_markers(self):
        data = config_data()
        data["gates"]["audio_domain"] = {"enabled": True, "markers": ["marker"]}
        config = validate_config(data)
        self.assertTrue(config.gates.audio_domain.enabled)
        self.assertEqual(config.gates.audio_domain.markers, ["marker"])

    def test_extra_keys_and_fallback_fields_are_rejected(self):
        cases = (
            ("extra", lambda data: data.update(extra=True)),
            ("models.executor", lambda data: data["models"].update(executor="fallback")),
            ("models.reviewer", lambda data: data["models"].update(reviewer="fallback")),
            ("routing", lambda data: data.update(routing={"default": "fallback"})),
            ("limits.extra", lambda data: data["limits"].update(extra=1)),
            ("dependencies.extra", lambda data: data["dependencies"].update(extra=[])),
            ("gates.extra", lambda data: data["gates"].update(extra={})),
            (
                "gates.audio_domain.extra",
                lambda data: data["gates"]["audio_domain"].update(extra=True),
            ),
            ("worktree.extra", lambda data: data["worktree"].update(extra=True)),
        )
        for path, mutate in cases:
            with self.subTest(path=path):
                data = config_data()
                mutate(data)
                self.assert_schema_error(lambda data=data: validate_config(data), path)

    def test_required_sections_must_be_present(self):
        for key in ("models", "routes", "limits"):
            with self.subTest(key=key):
                data = config_data()
                del data[key]
                self.assert_schema_error(lambda data=data: validate_config(data), key)

    def test_models_and_routes_must_be_nonempty_and_typed(self):
        cases = (
            ("models.router", lambda data: data["models"].update(router=" ")),
            ("models.router", lambda data: data["models"].update(router=1)),
            ("routes", lambda data: data.update(routes={})),
            ("routes", lambda data: data.update(routes=[])),
            ("routes.", lambda data: data["routes"].update({"": "model"})),
            ("routes.executor", lambda data: data["routes"].update(executor=" ")),
        )
        for path, mutate in cases:
            with self.subTest(path=path, mutate=mutate):
                data = config_data()
                mutate(data)
                self.assert_schema_error(lambda data=data: validate_config(data), path)

    def test_limits_and_timeout_are_strict_positive_integers(self):
        cases = []
        for field in ("max_again", "max_denied"):
            for value in (0, -1, True, 1.5, "2"):
                cases.append((f"limits.{field}", field, value))
        for path, field, value in cases:
            with self.subTest(path=path, value=value):
                data = config_data()
                data["limits"][field] = value
                self.assert_schema_error(lambda data=data: validate_config(data), path)
        for value in (0, False, 1.5, "1800"):
            with self.subTest(path="timeout_seconds", value=value):
                data = config_data()
                data["timeout_seconds"] = value
                self.assert_schema_error(lambda data=data: validate_config(data), "timeout_seconds")

    def test_absolute_worktree_and_state_paths_are_rejected(self):
        cases = (
            ("worktree.path", "/tmp/worktree"),
            ("worktree.path", r"C:\worktree"),
            ("worktree.path", r"\\server\worktree"),
            ("state_dir", "/tmp/state"),
            ("state_dir", r"C:\state"),
        )
        for path, value in cases:
            with self.subTest(path=path, value=value):
                data = config_data()
                if path == "state_dir":
                    data[path] = value
                else:
                    data["worktree"]["path"] = value
                self.assert_schema_error(lambda data=data: validate_config(data), path)

    def test_relative_worktree_and_state_paths_are_accepted(self):
        data = config_data()
        data["worktree"]["path"] = "../temporary-worktree"
        data["state_dir"] = "var/state"
        config = validate_config(data)
        self.assertEqual(config.worktree.path, "../temporary-worktree")
        self.assertEqual(config.state_dir, "var/state")

    def test_string_lists_and_audio_gate_flags_are_validated(self):
        cases = (
            ("dependencies.approved[0]", lambda data: data["dependencies"].update(approved=[""])),
            ("dependencies.approved[0]", lambda data: data["dependencies"].update(approved=[1])),
            ("gates.audio_domain.markers[0]", lambda data: data["gates"]["audio_domain"].update(markers=[" "])),
            ("gates.audio_domain.enabled", lambda data: data["gates"]["audio_domain"].update(enabled=1)),
        )
        for path, mutate in cases:
            with self.subTest(path=path):
                data = config_data()
                mutate(data)
                self.assert_schema_error(lambda data=data: validate_config(data), path)

    def test_enabled_audio_gate_requires_nonempty_markers(self):
        data = config_data()
        data["gates"]["audio_domain"] = {"enabled": True, "markers": []}
        self.assert_schema_error(lambda: validate_config(data), "gates.audio_domain.markers")


class RouterTests(SchemaTestCase):
    def setUp(self):
        self.config = validate_config(config_data())

    def test_valid_router_decision_is_returned(self):
        decision = validate_router(router_data(), self.config)
        self.assertIsInstance(decision, RouterDecision)
        self.assertEqual(decision.executor, "executor")
        self.assertEqual(decision.gate, [["python", "-m", "unittest"]])
        self.assertEqual(decision.scope_files, ["src/**/*.py", "tests/test_example.py"])

    def test_all_fields_are_required_and_extra_fields_are_rejected(self):
        for key in router_data():
            with self.subTest(missing=key):
                data = router_data()
                del data[key]
                self.assert_schema_error(lambda data=data: validate_router(data, self.config), key)
        data = router_data()
        data["status"] = "approved"
        self.assert_schema_error(lambda: validate_router(data, self.config), "status")

    def test_executor_and_reviewer_must_be_known_nonempty_routes(self):
        for field in ("executor", "reviewer"):
            for value in ("", "unknown", 1):
                with self.subTest(field=field, value=value):
                    data = router_data()
                    data[field] = value
                    self.assert_schema_error(lambda data=data: validate_router(data, self.config), field)

    def test_gate_must_be_nonempty_argv_arrays_of_nonempty_strings(self):
        invalid_gates = (
            [],
            "python -m unittest",
            [[]],
            ["python -m unittest"],
            [["python", ""]],
            [["python", 1]],
            [[" "]],
        )
        for gate in invalid_gates:
            with self.subTest(gate=gate):
                data = router_data()
                data["gate"] = gate
                with self.assertRaises(SchemaError) as caught:
                    validate_router(data, self.config)
                self.assertTrue(caught.exception.path.startswith("gate"))

    def test_scope_files_must_be_safe_relative_posix_paths(self):
        invalid_scopes = (
            [],
            [""],
            [1],
            ["../secret"],
            ["src/../../secret"],
            [r"..\secret"],
            ["/absolute/path"],
            [r"C:\absolute\path"],
            ["C:/absolute/path"],
            [r"\\server\share"],
        )
        for scope in invalid_scopes:
            with self.subTest(scope=scope):
                data = router_data()
                data["scope_files"] = scope
                with self.assertRaises(SchemaError) as caught:
                    validate_router(data, self.config)
                self.assertTrue(caught.exception.path.startswith("scope_files"))

    def test_limits_are_strict_positive_integers_capped_by_global_limits(self):
        cases = (
            ("max_again", 0),
            ("max_again", True),
            ("max_again", 1.5),
            ("max_again", 4),
            ("max_denied", 0),
            ("max_denied", False),
            ("max_denied", "1"),
            ("max_denied", 3),
        )
        for field, value in cases:
            with self.subTest(field=field, value=value):
                data = router_data()
                data[field] = value
                self.assert_schema_error(lambda data=data: validate_router(data, self.config), field)

    def test_global_limit_boundaries_are_accepted(self):
        data = router_data()
        data["max_again"] = 3
        data["max_denied"] = 2
        decision = validate_router(data, self.config)
        self.assertEqual((decision.max_again, decision.max_denied), (3, 2))

    def test_router_can_only_narrow_previously_effective_limits(self):
        effective = {"max_again": 2, "max_denied": 1}
        data = router_data()
        decision = validate_router(data, self.config, effective)
        self.assertEqual((decision.max_again, decision.max_denied), (2, 1))

        for field, value in (("max_again", 3), ("max_denied", 2)):
            with self.subTest(field=field):
                invalid = router_data()
                invalid[field] = value
                self.assert_schema_error(
                    lambda invalid=invalid: validate_router(invalid, self.config, effective),
                    field,
                )

    def test_input_objects_are_copied_into_decisions(self):
        data = router_data()
        decision = validate_router(data, self.config)
        data["gate"][0].append("extra")
        data["scope_files"].append("other.py")
        self.assertEqual(decision.gate, [["python", "-m", "unittest"]])
        self.assertEqual(decision.scope_files, ["src/**/*.py", "tests/test_example.py"])


class ReviewerTests(SchemaTestCase):
    def test_valid_reviewer_decisions(self):
        for verdict, fix_prompt in (
            ("approved", ""),
            ("again", "Fix the failing test"),
            ("denied", ""),
        ):
            with self.subTest(verdict=verdict):
                decision = validate_reviewer(
                    {"verdict": verdict, "fix_prompt": fix_prompt, "reason": "Reason"}
                )
                self.assertIsInstance(decision, ReviewerDecision)
                self.assertEqual(decision.verdict, verdict)
                self.assertEqual(decision.fix_prompt, fix_prompt)
                self.assertEqual(decision.reason, "Reason")

    def test_reviewer_requires_exact_fields_and_valid_verdict(self):
        valid = {"verdict": "approved", "fix_prompt": "", "reason": "Reason"}
        for key in valid:
            with self.subTest(missing=key):
                data = dict(valid)
                del data[key]
                self.assert_schema_error(lambda data=data: validate_reviewer(data), key)
        for verdict in ("unknown", "", 1, None):
            with self.subTest(verdict=verdict):
                data = dict(valid, verdict=verdict)
                self.assert_schema_error(lambda data=data: validate_reviewer(data), "verdict")
        data = dict(valid, status="approved")
        self.assert_schema_error(lambda: validate_reviewer(data), "status")

    def test_reviewer_reason_and_conditional_fix_prompt_are_strict(self):
        valid = {"verdict": "approved", "fix_prompt": "", "reason": "Reason"}
        cases = (
            (dict(valid, reason=""), "reason"),
            (dict(valid, reason=" "), "reason"),
            (dict(valid, reason=1), "reason"),
            (dict(valid, fix_prompt="unexpected"), "fix_prompt"),
            (dict(valid, fix_prompt=" "), "fix_prompt"),
            (dict(valid, verdict="denied", fix_prompt="unexpected"), "fix_prompt"),
            (dict(valid, verdict="again", fix_prompt=""), "fix_prompt"),
            (dict(valid, verdict="again", fix_prompt=" "), "fix_prompt"),
            (dict(valid, fix_prompt=None), "fix_prompt"),
        )
        for data, path in cases:
            with self.subTest(data=data):
                self.assert_schema_error(lambda data=data: validate_reviewer(data), path)


class StateTests(SchemaTestCase):
    def test_valid_state_and_rejected_queue(self):
        state = state_data()
        rejected = rejected_data()
        self.assertEqual(validate_state(state), state)
        self.assertEqual(validate_rejected(rejected), rejected)

    def test_state_requires_every_top_level_field(self):
        for key in state_data():
            with self.subTest(missing=key):
                data = state_data()
                del data[key]
                self.assert_schema_error(lambda data=data: validate_state(data), key)

    def test_nested_state_fields_are_required(self):
        cases = (
            ("run_options.max_again", lambda data: data["run_options"].pop("max_again")),
            ("tasks.T001.status", lambda data: data["tasks"]["T001"].pop("status")),
            (
                "tasks.T001.history[0].verdict",
                lambda data: data["tasks"]["T001"]["history"][0].pop("verdict"),
            ),
        )
        for path, mutate in cases:
            with self.subTest(path=path):
                data = state_data()
                mutate(data)
                self.assert_schema_error(lambda data=data: validate_state(data), path)

    def test_extra_state_fields_are_rejected_at_every_level(self):
        cases = (
            ("extra", lambda data: data.update(extra=True)),
            ("run_options.extra", lambda data: data["run_options"].update(extra=1)),
            ("tasks.T001.extra", lambda data: data["tasks"]["T001"].update(extra=1)),
            (
                "tasks.T001.history[0].extra",
                lambda data: data["tasks"]["T001"]["history"][0].update(extra=1),
            ),
        )
        for path, mutate in cases:
            with self.subTest(path=path):
                data = state_data()
                mutate(data)
                self.assert_schema_error(lambda data=data: validate_state(data), path)

    def test_state_enums_and_schema_version_are_strict(self):
        cases = (
            ("schema_version", 2, "schema_version"),
            ("mode", "resume", "mode"),
            ("status", "pending", "status"),
        )
        for field, value, path in cases:
            with self.subTest(field=field):
                data = state_data()
                data[field] = value
                self.assert_schema_error(lambda data=data: validate_state(data), path)
        nested_cases = (
            ("status", "unknown", "tasks.T001.status"),
            ("line_number", 0, "tasks.T001.line_number"),
        )
        for field, value, path in nested_cases:
            with self.subTest(field=field):
                data = state_data()
                data["tasks"]["T001"][field] = value
                self.assert_schema_error(lambda data=data: validate_state(data), path)
        data = state_data()
        data["tasks"]["T001"]["history"][0]["event"] = "unknown"
        self.assert_schema_error(lambda: validate_state(data), "tasks.T001.history[0].event")
        data = state_data()
        data["tasks"]["T001"]["history"][0]["verdict"] = "invalid"
        self.assert_schema_error(lambda: validate_state(data), "tasks.T001.history[0].verdict")

    def test_state_counters_and_run_options_have_strict_boundaries(self):
        cases = (
            ("max_tasks", 0, "run_options.max_tasks"),
            ("timeout_seconds", 0, "run_options.timeout_seconds"),
            ("max_again", 0, "run_options.max_again"),
            ("max_denied", True, "run_options.max_denied"),
        )
        for field, value, path in cases:
            with self.subTest(path=path):
                data = state_data()
                data["run_options"][field] = value
                self.assert_schema_error(lambda data=data: validate_state(data), path)
        task_cases = (
            ("again_count", -1),
            ("denied_count", -1),
            ("max_again", 0),
            ("max_again", 4),
            ("max_denied", 0),
            ("max_denied", 3),
        )
        for field, value in task_cases:
            with self.subTest(field=field, value=value):
                data = state_data()
                data["tasks"]["T001"][field] = value
                self.assert_schema_error(
                    lambda data=data: validate_state(data), f"tasks.T001.{field}"
                )

    def test_task_dictionary_key_must_match_task_id(self):
        data = state_data()
        data["tasks"]["T001"]["task_id"] = "T999"
        self.assert_schema_error(lambda: validate_state(data), "tasks.T001.task_id")

    def test_state_requires_utc_timestamps_and_absolute_canonical_paths(self):
        cases = (
            ("started_at", "not-a-date", "started_at"),
            ("updated_at", "2026-12-30T12:01:00", "updated_at"),
            ("finished_at", "2026-12-30T13:00:00+03:00", "finished_at"),
            ("repo_root", "repo", "repo_root"),
            ("worktree_path", "worktree", "worktree_path"),
            ("tasks_path", "tasks.md", "tasks_path"),
            ("config_path", "config.json", "config_path"),
            ("constitution_path", "constitution.md", "constitution_path"),
            ("stop_file", "STOP", "stop_file"),
        )
        for field, value, path in cases:
            with self.subTest(field=field):
                data = state_data()
                data[field] = value
                self.assert_schema_error(lambda data=data: validate_state(data), path)

    def test_nullable_and_empty_string_state_values_follow_contract(self):
        data = state_data()
        data["finished_at"] = "2026-12-30T13:00:00Z"
        data["run_options"]["max_tasks"] = None
        data["current_task_id"] = None
        data["exit_code"] = 4
        data["error"] = ""
        data["tasks"]["T001"]["max_again"] = None
        data["tasks"]["T001"]["max_denied"] = None
        self.assertEqual(validate_state(data), data)

    def test_rejected_queue_requires_all_fields_and_no_extras(self):
        for key in rejected_data()[0]:
            with self.subTest(missing=key):
                entries = rejected_data()
                del entries[0][key]
                self.assert_schema_error(lambda entries=entries: validate_rejected(entries), f"[0].{key}")
        entries = rejected_data()
        entries[0]["status"] = "denied"
        self.assert_schema_error(lambda: validate_rejected(entries), "[0].status")
        self.assert_schema_error(lambda: validate_rejected({}), "$")

    def test_rejected_verdict_reason_counts_and_timestamp_are_strict(self):
        cases = (
            ("verdict", "approved", "[0].verdict"),
            ("reason", "", "[0].reason"),
            ("again_count", -1, "[0].again_count"),
            ("denied_count", 0, "[0].denied_count"),
            ("denied_count", True, "[0].denied_count"),
            ("timestamp", "2026-12-30", "[0].timestamp"),
            ("diff", None, "[0].diff"),
        )
        for field, value, path in cases:
            with self.subTest(field=field, value=value):
                entries = rejected_data()
                entries[0][field] = value
                self.assert_schema_error(lambda entries=entries: validate_rejected(entries), path)


if __name__ == "__main__":
    unittest.main()
