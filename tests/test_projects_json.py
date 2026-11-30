"""
ci/projects.json, sign.yml and keys/ must agree. Each firmware repo is named in three places, and
forgetting one is the easy mistake when onboarding a repo (the 4e skill points here):

  - every repo in projects.json is a choice in sign.yml's "repo" input, and nothing else is
  - every app-signing project's key variable is named STATICALLY in sign.yml (never
    secrets[<computed>]: that hands a job every secret, CodeQL actions/excessive-secrets-exposure)
  - every app-signing project's public key is committed, is P-256, and its fingerprint is in keys/README.md
  - every project's chip, board and name pass the same rules the server and the manifest use
"""
import importlib.util
import json
import re

import pytest

from conftest import ROOT
from plonkmanifest import BOARD_RE, CHIP_RE, PROJECT_RE, image_file_names

SIGN_YML = (ROOT / ".github" / "workflows" / "sign.yml").read_text()
REPOS = json.loads((ROOT / "ci" / "projects.json").read_text())["repos"]
APP_SIGNED = {repo: cfg for repo, cfg in REPOS.items() if cfg.get("app_signing")}


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_sign_yml_offers_exactly_the_repos_in_projects_json():
    options = re.search(r"options: \[([^\]]*)\]", SIGN_YML).group(1)
    assert sorted(o.strip() for o in options.split(",")) == sorted(REPOS)


@pytest.mark.parametrize("repo", sorted(REPOS))
def test_each_project_passes_the_servers_own_rules(repo):
    cfg = REPOS[repo]
    assert PROJECT_RE.fullmatch(cfg["project"]) and CHIP_RE.fullmatch(cfg["chip"]) and BOARD_RE.fullmatch(cfg["board"])
    names = image_file_names(cfg["name"], cfg["project"], "1.2.3")
    assert names["factory"] == f"{cfg['name']}-factory-1.2.3.bin"


def test_no_secret_is_ever_looked_up_by_a_computed_name():
    """Inside a ${{ }} expression, that is: the comments explaining the rule may mention it."""
    expressions = re.findall(r"\$\{\{(.*?)\}\}", SIGN_YML)
    assert expressions and not [e for e in expressions if "secrets[" in e]


@pytest.mark.parametrize("repo", sorted(APP_SIGNED))
def test_each_app_signing_project_is_wired_up_completely(repo):
    signing = load("release_check").app_signing_of(repo, REPOS[repo])          # scheme, fields, key committed
    key_var = signing["key_var"]
    # sign.yml names the secret statically, for exactly this key variable
    assert f"== '{key_var}' && secrets.{key_var} ||" in SIGN_YML
    # the committed key is a P-256 public key, and keys/README.md records its fingerprint
    load("esp_app_sign").public_point(str(ROOT / signing["pubkey"]))
    tool = importlib.util.module_from_spec(importlib.util.spec_from_loader(
        "pr", importlib.machinery.SourceFileLoader("pr", str(ROOT / "tools" / "plonk-release"))))
    tool.__spec__.loader.exec_module(tool)
    fingerprint = tool.fingerprint(str(ROOT / signing["pubkey"]))
    readme = (ROOT / "keys" / "README.md").read_text()
    assert f"`{fingerprint[:15]}…{fingerprint[-8:]}`" in readme
    assert int(signing["keep_clear_from"], 16) > 0
