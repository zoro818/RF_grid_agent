"""Register the Grid RCA agent + summarizer in Unity Catalog via MLflow.

Uses MLflow "models from code": the agent is logged as a code artifact and served
behind a Databricks Serving endpoint (fronted by AI Gateway). Register the two
components separately so the LLM behind each can be swapped independently.

Usage (from a Databricks notebook or with UC access):
    python -m mlops.register_model --name jio_mobility_prod.gold.grid_rca_agent_v1
"""
from __future__ import annotations

import argparse

import mlflow


def register(model_name: str, agent_module: str = "grid_rca.agent") -> str:
    """Log + register the tool-calling agent. Returns the registered model URI.

    TODO: point `python_model` / `lc_model` at the concrete servable object once
    the serving interface is chosen (MLflow ChatAgent is recommended on Databricks).
    """
    mlflow.set_registry_uri("databricks-uc")  # register into Unity Catalog

    with mlflow.start_run(run_name=f"register:{model_name}"):
        # NOTE: `build_langgraph_agent()` returns a LangGraph runnable. On Databricks
        # wrap it in mlflow.pyfunc / ChatAgent and log via models-from-code. Kept as a
        # TODO so this file imports cleanly without the full serving stack present.
        info = mlflow.langchain.log_model(  # type: ignore[attr-defined]
            lc_model=f"{agent_module.replace('.', '/')}.py",  # models-from-code path
            artifact_path="agent",
            registered_model_name=model_name,
            pip_requirements="requirements.txt",
        )
        return info.model_uri


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Register Grid RCA agent in UC")
    p.add_argument("--name", required=True, help="UC model name catalog.schema.model")
    return p.parse_args()


if __name__ == "__main__":  # pragma: no cover
    args = _parse_args()
    print("Registered:", register(args.name))
