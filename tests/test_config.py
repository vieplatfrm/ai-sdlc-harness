import copy

from harness import config as hc


def raw(cfg, sid, wf="sdlc"):
    """The step as written in harness.yaml (what config-check validates)."""
    return next(st for st in cfg["workflows"][wf]["steps"] if st["id"] == sid)


def test_default_config_is_valid(cfg):
    assert hc.check_config(cfg) == []


def test_config_rejects_input_that_no_role_outputs(cfg):
    bad = copy.deepcopy(cfg)
    raw(bad, "plan")["inputs"] = ["requirements.md", "missing.md"]
    errors = hc.check_config(bad)
    assert any("missing.md" in e and "not an output of an earlier step" in e for e in errors)


def test_config_rejects_input_from_a_later_role(cfg):
    bad = copy.deepcopy(cfg)
    raw(bad, "requirements")["inputs"] = ["plan.md"]
    assert any("plan.md" in e for e in hc.check_config(bad))


def test_config_rejects_two_writers_of_one_path(cfg):
    bad = copy.deepcopy(cfg)
    raw(bad, "plan")["outputs"][0]["path"] = "specs/{pbi}/adr-log.md"
    assert any("also written by step 'plan'" in e for e in hc.check_config(bad))


def test_config_rejects_unknown_validator_and_template(cfg):
    bad = copy.deepcopy(cfg)
    raw(bad, "requirements")["outputs"][0]["validators"] = ["nope"]
    raw(bad, "requirements")["outputs"][0]["template"] = "nope"
    errors = hc.check_config(bad)
    assert any("unknown validator 'nope'" in e for e in errors)
    assert any("template 'nope' not found" in e for e in errors)


def test_overrides_merge_maps_and_replace_lists(tmp_path):
    (tmp_path / "harness-overrides.yaml").write_text(
        "budgets:\n  section_lines: 20\ncommands:\n  lint:\n    - npm run lint\n")
    cfg = hc.load_config(tmp_path)
    assert cfg["budgets"]["section_lines"] == 20
    assert cfg["budgets"]["summary_lines"] == 3          # kept from defaults
    assert cfg["commands"]["lint"] == ["npm run lint"]  # list replaced


def test_path_guard_patterns(cfg):
    assert hc.allowed_write(cfg, "adr", "specs/123/adr-log.md", "123")
    assert hc.allowed_write(cfg, "adr", "specs/_project/adr/ADR-02.md", "123")   # the only ADR folder
    assert not hc.allowed_write(cfg, "adr", "specs/123/adr/ADR-02.md", "123")
    assert not hc.allowed_write(cfg, "adr", "specs/123/plan.md", "123")
    assert not hc.allowed_write(cfg, "plan", "specs/_project/adr/ADR-02.md", "123")   # only the SA writes ADRs
    assert not hc.allowed_write(cfg, "adr", "specs/124/adr-log.md", "123")
    assert hc.allowed_write(cfg, "implement", "src/auth/lock.cs", "123", "T-01")


def test_producers_and_consumers(cfg):
    assert hc.producer_of(cfg, "plan.md") == "plan"
    assert set(hc.consumers_of(cfg, "plan.md")) == {"adr", "test-spec", "implement", "quality"}


def test_variables_from_env_and_dotenv(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("# comment\n$REPO_SPEC=from-dotenv\nexport REPO_CODE='quoted'\n")
    monkeypatch.delenv("REPO_SPEC")
    monkeypatch.delenv("REPO_CODE")
    cfg = hc.load_config(tmp_path)
    assert cfg["repos"]["specs"] == "example-org/from-dotenv"   # $GITHUB_ORG from the environment
    assert cfg["repos"]["code"] == "example-org/quoted"


def test_variable_forms_and_missing():
    missing = set()
    env = {"A": "x"}
    assert hc.interpolate("$A/${A}/${B:-d}/$$A", env, missing) == "x/x/d/$A"
    assert not missing
    hc.interpolate({"k": ["$NOPE"]}, env, missing)
    assert missing == {"NOPE"}


def test_overrides_replace_variables_before_interpolation(tmp_path, monkeypatch):
    monkeypatch.delenv("REPO_AUDIT")
    (tmp_path / "harness-overrides.yaml").write_text("audit:\n  git_repo:\n    repo: acme/audit\n")
    assert hc.load_config(tmp_path)["audit"]["git_repo"]["repo"] == "acme/audit"


def test_code_repo_overrides_only_its_own_keys(tmp_path):
    """G34 (D13): the code repo sets commands and instructions; nothing else."""
    from harness import config as hc
    specs, code = tmp_path / "specs", tmp_path / "code"
    specs.mkdir()
    code.mkdir()
    (specs / "harness-overrides.yaml").write_text("commands:\n  tests:\n    - specs-test\n")
    (code / "harness-overrides.yaml").write_text(
        "commands:\n  lint:\n    - npx eslint .\ninstructions:\n  coding:\n    - javascript\n"
        "repos:\n  specs: evil/specs\n")
    env = {"GITHUB_ORG": "acme", "REPO_SPEC": "specs", "REPO_CODE": "code", "REPO_AUDIT": "audit",
           "REPO_PBI": "specs"}
    base = hc.load_config(specs, env=env)
    cfg = hc.load_config(specs, env=env, code_dir=code)
    assert cfg["commands"]["lint"] == ["npx eslint ."]
    assert cfg["commands"]["tests"] == ["specs-test"]           # not set by the code repo: kept
    assert cfg["instructions"]["coding"] == ["javascript"]
    assert cfg["repos"]["specs"] == base["repos"]["specs"]      # not a code-owned key
    assert hc.load_config(specs, env=env, code_dir=specs) == base


def test_the_code_repo_can_let_dev_write_more_files(cfg):
    """G50: the plan asks T-01 to add c8 to package.json, but dev could write only src/** and tests/**."""
    assert not hc.allowed_write(cfg, "implement", "package.json", "123", "T-01")
    cfg = copy.deepcopy(cfg)
    cfg["instructions"]["extra_write_paths"] = ["package.json", "package-lock.json"]
    assert hc.allowed_write(cfg, "implement", "package.json", "123", "T-01")
    assert hc.allowed_write(cfg, "implement", "src/app.js", "123", "T-01")
    assert not hc.allowed_write(cfg, "implement", "README.md", "123", "T-01")
    assert not hc.allowed_write(cfg, "adr", "package.json", "123")   # other roles: no change
    assert hc.check_config(cfg) == []
    cfg["instructions"]["extra_write_paths"] = ["../x", "/etc/passwd"]
    assert any("extra_write_paths" in e for e in hc.check_config(cfg))


def test_config_rejects_unknown_human_merge_and_method(cfg):
    bad = copy.deepcopy(cfg)
    bad["review"] = {"human_merge": "always", "merge_method": "fast"}
    errors = hc.check_config(bad)
    assert any("review.human_merge" in e for e in errors) and any("review.merge_method" in e for e in errors)


def test_review_block_is_defined_once(cfg):
    """The shipped harness.yaml had two `review:` keys. YAML kept the last one and dropped the first."""
    import re
    text = (hc.HARNESS_DIR / "harness.yaml").read_text()
    assert len(re.findall(r"^review:", text, re.M)) == 1
    assert {"discussion", "max_agent_rounds", "human_merge", "merge_method"} <= set(cfg["review"])


def test_default_workflow_is_valid_and_ordered(cfg):
    wf = hc.workflow(cfg)
    assert [s["id"] for s in wf["steps"]] == ["requirements", "plan", "adr", "test-spec", "implement", "quality",
                                              "deploy", "demo"]
    assert [s["role"] for s in wf["steps"]] == ["ba", "tl", "sa", "qe1", "dev", "qe2", "devops", "ba-demo"]
    assert hc.check_workflow(cfg) == []


def test_workflow_rejects_unknown_role_unearlier_need_and_skipped_input(cfg):
    bad = copy.deepcopy(cfg)
    bad["workflows"]["sdlc"]["steps"].append({"id": "x", "role": "nobody"})
    raw(bad, "requirements")["needs"] = ["quality"]
    errors = hc.check_workflow(bad)
    assert any("unknown role 'nobody'" in e for e in errors)
    assert any("needs 'quality', which is not an earlier step" in e for e in errors)
    skip = copy.deepcopy(cfg)
    raw(skip, "adr")["needs"] = ["requirements"]          # adr without plan: it reads plan.md
    assert any("'plan.md' is written by step 'plan'" in e for e in hc.check_workflow(skip))


def test_workflow_must_be_declared(cfg):
    bad = copy.deepcopy(cfg)
    bad["workflow"] = "nope"
    assert any("'nope' is not declared" in e for e in hc.check_config(bad))


def test_lite_workflow_is_valid_and_has_its_own_steps(cfg):
    assert hc.check_config(cfg) == []                       # every workflow is checked, not only the active one
    assert [s["id"] for s in hc.workflow(cfg, "lite")["steps"]] == ["product", "build"]
    lite = hc.resolve({**copy.deepcopy(cfg), "workflow": "lite"})
    assert hc.roles(lite) == ["product", "build"]
    assert hc.role_cfg(lite, "build")["agent"] == "sdlc-harness:pe"
    assert hc.roles(cfg) == ["requirements", "plan", "adr", "test-spec", "implement", "quality", "deploy", "demo"]


def test_roles_only_pick_the_agent(cfg):
    assert set(cfg["role_pool"]["sa"]) == {"label", "title", "agent", "model"}
    assert hc.role_cfg(cfg, "adr")["agent"] == "sdlc-harness:sa" and hc.role_cfg(cfg, "adr")["model"] == "strong"
    assert hc.role_cfg(cfg, "adr")["role"] == "sa"


def test_a_workflow_does_not_share_steps_with_another(cfg):
    """Steps are written inline: changing the product step of `lite` leaves `sdlc` alone."""
    changed = copy.deepcopy(cfg)
    raw(changed, "product", "lite")["outputs"][0]["path"] = "specs/{pbi}/brief.md"
    assert hc.workflow(changed, "lite")["steps"][0]["id"] == "product"
    assert raw(changed, "requirements")["outputs"][0]["path"] == "specs/{pbi}/requirements.md"


def test_a_code_step_is_found_by_its_outputs_not_its_name(cfg):
    assert hc.is_code_role(cfg, "implement") and not hc.is_code_role(cfg, "quality")
    assert hc.task_step(cfg) == "implement" and hc.first_step(cfg) == "requirements"
    lite = hc.resolve({**copy.deepcopy(cfg), "workflow": "lite"})
    assert hc.is_code_role(lite, "build") and hc.branch_template(lite, "build") == "feature/{pbi}"
    assert hc.role_for_branch(lite, "feature/7") == {"role": "build", "pbi": "7", "task": None}
    assert hc.role_for_branch(cfg, "feature/7-T-02") == {"role": "implement", "pbi": "7", "task": "T-02"}
    assert hc.role_for_branch(cfg, "spec/7/requirements") == {"role": "requirements", "pbi": "7", "task": None}
    assert hc.role_for_branch(cfg, "main") is None
    assert hc.needs_code(cfg, "plan") and hc.needs_code(cfg, "quality") and not hc.needs_code(cfg, "requirements")


def test_two_steps_may_write_one_path_in_different_workflows_only(cfg):
    assert hc.check_config(cfg) == []                       # implement and build both write src/**
    bad = copy.deepcopy(cfg)
    bad["workflows"]["lite"]["steps"].append(copy.deepcopy(raw(cfg, "implement")))
    bad["workflows"]["lite"]["steps"][-1]["needs"] = ["build"]
    assert any("path 'src/**' is also written by step" in e for e in hc.check_config(bad))


def test_branch_check_follows_the_step_branch_template(cfg):
    from harness.validators.code import check_branch_name
    lite = hc.resolve({**copy.deepcopy(cfg), "workflow": "lite"})
    assert check_branch_name("feature/7", "build", "7", None, lite) == []
    assert check_branch_name("feature/7-T-01", "build", "7", None, lite)
    assert check_branch_name("feature/7-T-01", "implement", "7", "T-01", cfg) == []
    assert check_branch_name("feature/7", "implement", "7", "T-01", cfg)


def test_the_instructions_follow_the_role_of_the_step(cfg):
    from harness import instructions_loader as il
    names = lambda c, step: {p.name for p in il.select(c, step)}   # noqa: E731
    assert "conventional.md" in names(cfg, "implement") and "conventional.md" not in names(cfg, "requirements")
    lite = hc.resolve({**copy.deepcopy(cfg), "workflow": "lite"})
    assert {"conventional.md", "gitflow.md"} <= names(lite, "build")      # a code step gets the dev instructions
    assert "conventional.md" not in names(lite, "product")


def test_every_role_has_a_label_a_full_title_and_an_agent(cfg):
    assert cfg["role_pool"]["po"]["title"] == "Product Owner" and cfg["role_pool"]["pe"]["title"] == "Product Engineer"
    assert hc.role_title(cfg, "adr") == "Solution Architect"
    bad = copy.deepcopy(cfg)
    del bad["role_pool"]["ba"]["title"]
    assert any("roles.ba: needs a `title`" in e for e in hc.check_config(bad))
