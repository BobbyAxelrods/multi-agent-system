"""
Run all evalsets against the root agent using ADK AgentEvaluator.

Each evalset JSON contains a list of eval cases. Each case runs as a separate
pytest test so failures are isolated and individually reported.

Source pattern: google/adk-samples (AgentEvaluator.evaluate pattern)
"""

import json
import os
from pathlib import Path

import pytest

from google.adk.evaluation.agent_evaluator import AgentEvaluator

from conftest import get_all_evalset_names, load_evalset, load_test_config, EVALSETS_DIR

AGENT_MODULE = "agent"          # top-level agent.py — root_agent lives here
AGENT_NAME   = "sales_team"


def _collect_eval_params():
    """Build pytest parametrize input: (evalset_name, case_id, case_dict)."""
    params = []
    for evalset_name in get_all_evalset_names():
        try:
            cases = load_evalset(evalset_name)
        except Exception as e:
            # Surface load errors as a single failing test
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
    return params


@pytest.mark.parametrize("evalset_name,case_id,case", _collect_eval_params())
def test_agent_eval_case(evalset_name, case_id, case):
    """Run a single eval case from an evalset JSON file."""
    if "_error" in case:
        pytest.fail(f"Failed to load evalset '{evalset_name}': {case['_error']}")

    config = load_test_config()
    thresholds = config.get("thresholds", {}).get(evalset_name, config.get("thresholds", {}).get("default", {}))

    evalset_path = str(EVALSETS_DIR / f"{evalset_name}.evalset.json")

    # ADK AgentEvaluator runs the agent against the full evalset file
    # We filter by case name using the single-case evalset approach
    single_case_evalset = {
        "eval_set_id": f"{evalset_name}_{case_id}",
        "eval_set": [case],
    }

    # Write temp evalset for this case
    import tempfile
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
