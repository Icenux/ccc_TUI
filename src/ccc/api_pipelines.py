"""Workflows (ccc.pipelines, the Workflow tab) over the HTTP API (see ccc.api, #435): the app sees them and
their runs, starts one, approves or rejects the step a run waits at, and stops a run. It doesn't change them
(no editor, schedule switch, import or rerun from a node) and never gets a definition's nodes or secrets.
The paths are `pipelines`: `workflows` are a conversation's chain of agents (Hooks, ccc.workflows).

GET  /api/v1/pipelines                      every workflow: name, title, description, steps, triggers, enabled,
                                            next_run_at, inputs [{name, default, description}], last_run
GET  /api/v1/pipelines/{name}/runs?limit=   its runs, the newest first
POST /api/v1/pipelines/{name}/run           {"inputs": {name: text}}: start it (inputs left out take their defaults)
GET  /api/v1/pipeline-runs/{id}             a run with its nodes: status, what each was given and gave back
POST /api/v1/pipeline-runs/{id}/stop        stop it (409 when it has ended)
POST /api/v1/pipeline-runs/{id}/answer      {"approve": bool, "note"}: the step it waits at (409 when none waits)

Every one but the list answers with the run as GET pipeline-runs/{id} shows it.

Starting one is allowed only when the computer allows the app to skip permission checks
(`ccc api skip-permissions on`, ccc.api_scope): a workflow's AI nodes run with bypassPermissions, its shell nodes
run commands — in folders the workflow names, not the allowed roots — and the app's inputs go into them. Without
it the app may still follow the runs, approve or reject a step and stop a run (`can_run` in the list says which)."""
from __future__ import annotations

from http import HTTPStatus

from ccc import api_scope, pipelines
from ccc.api_common import ApiError, flag_of, int_of, iso, route, text_of
from ccc.i18n import _
from ccc.models import PipelineRun

OUTPUT_CHARS = 4000  # of a node's input / output: enough to read on a phone, the rest is on the computer
RUNS_LIMIT = 20
_NAME = r"([A-Za-z0-9][A-Za-z0-9._-]{0,63})"  # pipelines._NAME


def _cut(text: str) -> str:
    return text if len(text) <= OUTPUT_CHARS else text[:OUTPUT_CHARS] + "…"


class PipelineEndpoints:
    def _pipeline_routes(self) -> list:
        ok = route
        return [
            ok(r"/pipelines", lambda ids, q, b: self.pipelines_list()),
            ok(rf"/pipelines/{_NAME}/runs", lambda ids, q, b: self.pipeline_runs(*ids, int_of(q, "limit") or RUNS_LIMIT)),
            ok(rf"/pipelines/{_NAME}/run", lambda ids, q, b: self.run_pipeline(*ids, b), "POST", HTTPStatus.CREATED),
            ok(r"/pipeline-runs/(\d+)", lambda ids, q, b: self.pipeline_run(*ids)),
            ok(r"/pipeline-runs/(\d+)/stop", lambda ids, q, b: self.stop_pipeline_run(*ids), "POST"),
            ok(r"/pipeline-runs/(\d+)/answer", lambda ids, q, b: self.answer_pipeline_run(*ids, b), "POST"),
        ]

    def _pipeline(self, name: str):
        found = self.storage.find_pipeline(name)
        if found is None:
            raise ApiError(HTTPStatus.NOT_FOUND, _("No workflow “{name}”.").format(name=name))
        return found

    def _pipeline_run(self, run_id: int) -> PipelineRun:
        run = self.storage.find_pipeline_run(run_id)
        if run is None:
            raise ApiError(HTTPStatus.NOT_FOUND, _("No workflow run {id}.").format(id=run_id))
        return run

    def _run_summary(self, run: PipelineRun) -> dict:
        return {
            "id": run.id, "pipeline": run.pipeline, "title": pipelines.title(run.definition),
            "status": run.status.value, "status_label": _(pipelines.STATUS_LABELS[run.status]),
            "finished": run.status in pipelines.FINISHED, "trigger": run.trigger, "error": run.error,
            "created_at": iso(run.created_at), "started_at": iso(run.started_at), "finished_at": iso(run.finished_at),
            "waiting_node": pipelines.waiting_node(self.storage, run.id),
        }

    def pipelines_list(self) -> list[dict]:
        listed = []
        for p in self.storage.list_pipelines():
            d = p.definition
            last = self.storage.list_pipeline_runs(p.name, limit=1)
            listed.append({
                "name": p.name, "title": pipelines.title(d), "description": d.get("description", ""),
                "steps": pipelines.describe(d), "triggers": [pipelines.trigger_text(t) for t in d["triggers"]],
                "enabled": p.enabled, "next_run_at": iso(p.next_run_at),
                "inputs": [{"name": name, "default": spec["default"], "description": spec.get("description", "")}
                           for name, spec in d["inputs"].items()],
                "last_run": self._run_summary(last[0]) if last else None,
                "can_run": api_scope.skip_allowed(self.storage),
            })
        return listed

    def pipeline_runs(self, name: str, limit: int = RUNS_LIMIT) -> list[dict]:
        self._pipeline(name)
        return [self._run_summary(r) for r in self.storage.list_pipeline_runs(name, limit=max(1, min(limit, 200)))]

    def pipeline_run(self, run_id: int) -> dict:
        run = self._pipeline_run(run_id)
        last = {}  # node → its last attempt (node_runs come oldest first)
        for record in self.storage.node_runs(run.id):
            last[record.node] = record
        nodes = []
        for node in run.definition["nodes"]:
            record = last.get(node["id"])
            status = record.status if record else "pending"
            nodes.append({
                "id": node["id"], "type": node["type"], "type_label": _(pipelines.KIND_LABELS[node["type"]]),
                "title": node.get("title", ""), "status": status,
                "status_label": _(pipelines.NODE_STATUS_LABELS.get(status, status)) if record else _("waits to run"),
                # Kept masked already (pipelines: secrets never reach the database).
                "input": _cut(record.input) if record else "", "output": _cut(record.output) if record else "",
                "error": _cut(record.error) if record else "", "attempt": record.attempt if record else 0,
            })
        return {**self._run_summary(run), "input": run.input, "nodes": nodes}

    def run_pipeline(self, name: str, body: dict) -> dict:
        self._pipeline(name)
        if not api_scope.skip_allowed(self.storage):
            raise ApiError(HTTPStatus.FORBIDDEN, _("Starting a workflow from the app is not allowed: its steps run "
                                                   "commands and Claude without permission checks. Allow it on the "
                                                   "computer: ccc api skip-permissions on"))
        inputs = body.get("inputs")
        inputs = {} if inputs is None else inputs
        if not isinstance(inputs, dict) or not all(isinstance(v, str) for v in inputs.values()):
            raise ApiError(HTTPStatus.BAD_REQUEST, _("inputs must map input names to texts."))
        try:
            run = pipelines.start(self.storage, name, inputs)
        except ValueError as error:
            raise ApiError(HTTPStatus.BAD_REQUEST, str(error)) from None
        return self.pipeline_run(run.id)

    def stop_pipeline_run(self, run_id: int) -> dict:
        self._pipeline_run(run_id)
        if not pipelines.stop(self.storage, run_id):
            raise ApiError(HTTPStatus.CONFLICT, _("The run has ended."))
        return self.pipeline_run(run_id)

    def answer_pipeline_run(self, run_id: int, body: dict) -> dict:
        self._pipeline_run(run_id)
        if body.get("approve") is None:
            raise ApiError(HTTPStatus.BAD_REQUEST, _("Approve or reject? (approve: true or false)"))
        approve = flag_of(body, "approve", False)
        if pipelines.answer(self.storage, run_id, approve, text_of(body, "note").strip()) is None:
            raise ApiError(HTTPStatus.CONFLICT, _("The run waits for no approval."))
        return self.pipeline_run(run_id)
