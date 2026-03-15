"""
Run a selected subset of evalsets.

Usage:
    pytest tests/evaluation/test_selected_evalsets.py --evalsets guardrail -v
    pytest tests/evaluation/test_selected_evalsets.py --evalsets guardrail,product_info -v

If --evalsets is not specified, all evalsets are run (same as test_all_evalsets.py).
"""

import json
import os
import tempfile

import pytest

from google.adk.evaluation.agent_evaluator import AgentEvaluator

from conftest import (
    get_all_evalset_names,
    load_evalset,
    load_test_config,
    EVALSETS_DIR,
)

AGENT_MODULE = "agent"


def pytest_generate_tests(metafunc):
    if "evalset_name" not in metafunc.fixturenames:
        return

    raw = metafunc.config.getoption("--evalsets", default=None)
    if raw:
        names = [n.strip() for n in raw.split(",") if n.strip()]
    else:
        names = get_all_evalset_names()

    params = []
    for evalset_name in names:
        try:
            cases = load_evalset(evalset_name)
        except FileNotFoundError as e:
            params.append(
                pytest.param(
                    evalset_name, "LOAD_ERROR", {"_error": str(e)},
                    id=f"{evalset_name}::LOAD_ERROR",
                    marks=pytest.mark.xfail(reason=str(e)),
                )
            )
            continue
        for case in cases:
            case_id = case.get("name", case.get("id", "unnamed"))
            params.append(
                pytest.param(
                    evalset_name, case_id, case,
                    id=f"{evalset_name}::{case_id}",
                )
            )

    metafunc.parametrize("evalset_name,case_id,case", params)


def test_selected_eval_case(evalset_name, case_id, case):
    if "_error" in case:
        pytest.fail(f"Failed to load evalset '{evalset_name}': {case['_error']}")

    single_case_evalset = {
        "eval_set_id": f"{evalset_name}_{case_id}",
        "eval_set": [case],
    }

    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".json", delete=False, encoding="utf-8"
    ) as tmp:
        json.dump(single_case_evalset, tmp)
        tmp_path = tmp.name

    try:
        AgentEvaluator.evaluate(
            agent_module_file_path=AGENT_MODULE,
            eval_dataset_file_path_or_dir=tmp_path,
            num_runs=1,
        )
    finally:
        os.unlink(tmp_path)
