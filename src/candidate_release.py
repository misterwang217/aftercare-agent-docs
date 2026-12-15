"""Build or check a local aftercare release candidate."""

import argparse
import hashlib
import json
import platform
import sqlite3
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from aftercare import MAX_MODEL_ROUNDS, MAX_TOOL_CALLS, SYSTEM_PROMPT, schemas
import commerce_model
from project_paths import ROOT


MANIFEST = "release-manifest.json"
FILES = (
    "README.md",
    "AGENTS.md",
    "PROJECT_PLAN.md",
    "BUSINESS_RULES.md",
    "ACCEPTANCE_CASES.md",
    "docs/CODEX_HANDOFF.md",
    "docs/中文电商售后 Agent 项目一开发与验收计划书.md",
    "src/aftercare.py",
    "src/phase1.py",
    "src/project_paths.py",
    "src/aftercare_web.py",
    "src/partial_returns.py",
    "src/logistics.py",
    "src/catalog.py",
    "src/audit_p0.py",
    "src/purchased_data.py",
    "src/commerce_data.py",
    "src/commerce_agent.py",
    "src/commerce_catalog_data.py",
    "src/commerce_coupons.py",
    "src/commerce_guest.py",
    "src/commerce_model.py",
    "src/commerce_portal.py",
    "src/commerce_recent.py",
    "src/commerce_recommend.py",
    "src/commerce_shipping.py",
    "src/shopping_goals.sql",
    "src/shopping_goals.py",
    "src/shopping_goal_model.py",
    "src/shopping_goal_demo.py",
    "src/shopping_goal_acceptance.py",
    "src/replay_simulated_orders.py",
    "src/return_service.py",
    "src/return_service.sql",
    "src/return_demo.py",
    "AGENT_BUILD_TASK.md",
    "src/prepare_evaluation.py",
    "src/verify_deepseek.py",
    "src/candidate_release.py",
    "tests/requirements-web-test.txt",
    "web/index.html",
    "web/style.css",
    "web/app.js",
    "web/merchant.html",
    "web/merchant.js",
    "web/commerce.html",
    "web/commerce.css",
    "web/commerce.js",
    "tests/test_aftercare.py",
    "tests/test_commerce_agent.py",
    "tests/test_return_service.py",
    "tests/web_return_increment.py",
    "tests/web_acceptance.py",
    "tests/live_web_acceptance.py",
    "tests/test_partial_returns.py",
    "tests/test_purchased_data.py",
    "tests/web_partial_returns.py",
    "tests/test_logistics.py",
    "tests/web_logistics.py",
    "tests/test_catalog.py",
    "tests/web_catalog.py",
    "tests/web_commerce.py",
    "tests/web_commerce_agent.py",
    "tests/web_commerce_live.py",
    "tests/web_commerce_guest.py",
    "tests/web_commerce_catalogue.py",
    "tests/web_commerce_recent.py",
    "tests/web_commerce_shipping.py",
    "src/commerce_holdout.py",
    "evaluation/inputs/dev.json",
    "evaluation/inputs/holdout.json",
    "evaluation/scoring/dev.json",
    "evaluation/scoring/holdout.json",
    "evaluation/scoring/index.csv",
    "evaluation/scoring/manifest.json",
    "skill文档/webapp-testing/scripts/with_server.py",
    "skill文档/webapp-testing/LICENSE.txt",
)
MODEL_ID = commerce_model.MODEL_ID
MODEL_BASE = commerce_model.MODEL_BASE
DEMO_FILES = ("demo/commerce.sqlite", "demo/accounts.json")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def frozen_model():
    return {
        "endpoint": MODEL_BASE + "/chat/completions",
        "id": MODEL_ID,
        "reference_version": "DeepSeek-V4.1-Flash-1017",
        "thinking": "disabled",
        "system_prompt_sha256": sha256(SYSTEM_PROMPT.encode()),
        "tool_schema_sha256": sha256(json_bytes(schemas())),
        "commerce_prompt_sha256": sha256(commerce_model.PROMPT.encode()),
        "commerce_tool_schema_sha256": sha256(json_bytes(commerce_model.TOOLS)),
        "max_model_rounds": MAX_MODEL_ROUNDS,
        "max_tool_calls": MAX_TOOL_CALLS,
        "interactive_transport_retries": 1,
        "holdout_transport_attempts": 1,
    }


def build_candidate(version, output, demo=None):
    contents = {name: (ROOT / name).read_bytes() for name in FILES}
    if demo:
        contents.update({name: (demo / Path(name).name).read_bytes() for name in DEMO_FILES})
    hashes = {name: sha256(data) for name, data in contents.items()}
    evaluation = json.loads(contents["evaluation/scoring/manifest.json"])
    if any(hashes.get(f"evaluation/{name}") != value for name, value in evaluation["files_sha256"].items()):
        raise ValueError("D2 冻结文件发生变化")
    manifest = {
        "version": version,
        "status": "候选，待真实模型网页及留出验收",
        "policy": evaluation["policy"],
        "model": frozen_model(),
        "build_runtime": {"python": platform.python_version(), "sqlite": sqlite3.sqlite_version},
        "evaluation": {
            "version": evaluation["version"],
            "split_sizes": evaluation["split_sizes"],
            "source_sha256": evaluation["source_sha256"],
        },
        "files_sha256": hashes,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, "x", compression=ZIP_DEFLATED) as archive:
        for name, data in contents.items():
            archive.writestr(name, data)
        archive.writestr(MANIFEST, json_bytes(manifest))
    checksum = sha256(output.read_bytes())
    output.with_suffix(output.suffix + ".sha256").write_text(f"{checksum}  {output.name}\n", encoding="ascii")
    print(f"{version}：{len(contents)} 个源码、文档和验收文件；ZIP SHA-256 {checksum}")


def verify_candidate(manifest_path):
    manifest = json.loads(manifest_path.read_bytes())
    checksums = manifest["files_sha256"]
    if checksums.keys() not in (set(FILES), set(FILES + DEMO_FILES)) or manifest["model"] != frozen_model():
        raise ValueError("候选清单与当前代码或模型配置不一致")
    for name, checksum in checksums.items():
        if sha256((ROOT / name).read_bytes()) != checksum:
            raise ValueError(f"候选文件校验失败 {name}")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    build = commands.add_parser("build")
    build.add_argument("--version", required=True)
    build.add_argument("--output", required=True, type=Path)
    build.add_argument("--demo", type=Path, help="bundle a verified synthetic commerce seed and account file")
    check = commands.add_parser("check")
    check.add_argument("--manifest", type=Path, default=ROOT / MANIFEST)
    args = parser.parse_args()
    if args.action == "build":
        build_candidate(args.version, args.output, args.demo)
    else:
        manifest = verify_candidate(args.manifest)
        print(f"{manifest['version']} 候选校验通过，{len(manifest['files_sha256'])} 个文件与冻结清单一致")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as error:
        raise SystemExit(str(error))
