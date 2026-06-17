"""
jarvis/plugins/cicd.py - CI/CD pipeline status checker.

Features:
  - Check GitHub Actions workflow status
  - View recent workflow runs
  - Get build status for specific workflows
  - Monitor deployment pipelines

Setup:
  Uses GITHUB_TOKEN from .env for GitHub API access.
  For other CI/CD systems, add their tokens to .env:
  - CIRCLECI_TOKEN for CircleCI
  - TRAVIS_TOKEN for Travis CI
  - JENKINS_URL + JENKINS_TOKEN for Jenkins
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any

import requests

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.cicd")

HEADERS = {"Accept": "application/vnd.github.v3+json"}
_rates = {"remaining": 60, "reset": 0}


class CICDPlugin(Plugin):
    name = "cicd"

    def __init__(self):
        self.token = os.getenv("GITHUB_TOKEN", "").strip()
        if self.token:
            HEADERS["Authorization"] = f"token {self.token}"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "ci_status",
                "description": (
                    "Check CI/CD pipeline status for a GitHub repository. "
                    "Shows latest workflow runs and their status."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "repo": {
                            "type": "string",
                            "description": "Repository in 'owner/repo' format",
                        },
                        "workflow": {
                            "type": "string",
                            "description": "Specific workflow name (e.g. 'CI', 'Deploy')",
                        },
                    },
                    "required": ["repo"],
                },
            },
            {
                "name": "ci_runs",
                "description": "Get recent CI/CD pipeline runs for a repository.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "repo": {
                            "type": "string",
                            "description": "Repository in 'owner/repo' format",
                        },
                        "limit": {
                            "type": "integer",
                            "description": "Number of recent runs to show",
                            "default": 5,
                        },
                    },
                    "required": ["repo"],
                },
            },
            {
                "name": "ci_trigger",
                "description": "Trigger a workflow run manually (requires write access).",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "repo": {
                            "type": "string",
                            "description": "Repository in 'owner/repo' format",
                        },
                        "workflow": {
                            "type": "string",
                            "description": "Workflow filename or ID to trigger",
                        },
                        "branch": {
                            "type": "string",
                            "description": "Branch to run workflow on",
                            "default": "main",
                        },
                    },
                    "required": ["repo", "workflow"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        if not self.token:
            return "GitHub token not configured. Add GITHUB_TOKEN to .env"

        match tool_name:
            case "ci_status":
                return self._status(args["repo"], args.get("workflow"))
            case "ci_runs":
                return self._runs(args["repo"], args.get("limit", 5))
            case "ci_trigger":
                return self._trigger(
                    args["repo"],
                    args["workflow"],
                    args.get("branch", "main"),
                )
        return "Unknown CI/CD command."

    def _request(self, method: str, endpoint: str, **kwargs) -> tuple[dict | list, int]:
        """Make GitHub API request."""
        global _rates

        url = f"https://api.github.com{endpoint}"
        try:
            response = requests.request(
                method,
                url,
                headers=HEADERS,
                timeout=15,
                **kwargs,
            )

            _rates["remaining"] = int(response.headers.get("X-RateLimit-Remaining", 60))
            _rates["reset"] = int(response.headers.get("X-RateLimit-Reset", 0))

            if response.status_code == 200:
                return response.json(), response.status_code
            elif response.status_code == 404:
                return {"error": "Not found"}, 404
            elif response.status_code == 403:
                return {"error": "Rate limit exceeded or forbidden"}, 403
            elif response.status_code == 401:
                return {"error": "Invalid GitHub token"}, 401
            else:
                return {"error": response.text[:200]}, response.status_code

        except Exception as e:
            logger.error("GitHub API error: %s", e)
            return {"error": str(e)}, 500

    def _status(self, repo: str, workflow: str | None) -> str:
        if workflow:
            endpoint = f"/repos/{repo}/actions/workflows/{workflow}/runs"
        else:
            endpoint = f"/repos/{repo}/actions/runs"

        data, status = self._request("GET", endpoint)

        if "error" in data:
            return f"Could not get CI status: {data['error']}"

        if workflow:
            # Get workflow info
            wf_data, _ = self._request("GET", f"/repos/{repo}/actions/workflows/{workflow}")
            wf_name = wf_data.get("name", workflow)
        else:
            wf_name = "All workflows"

        runs = data.get("workflow_runs", []) if not workflow else data.get("runs", [])[:5]

        if not runs:
            return f"No recent CI runs found for {repo}."

        # Latest run
        latest = runs[0]
        status = latest.get("conclusion", latest.get("status", "unknown"))
        branch = latest.get("head_branch", "unknown")
        commit = latest.get("head_commit", {}).get("message", "unknown")[:50]
        actor = latest.get("actor", {}).get("login", "unknown")
        created = latest.get("created_at", "")[:16]
        url = latest.get("html_url", "")

        status_emoji = {
            "success": "✓",
            "failure": "✗",
            "cancelled": "⊘",
            "in_progress": "◐",
            "queued": "○",
            "skipped": "⊝",
        }.get(status, "?")

        output = (
            f"**CI Status: {repo}**\n"
            f"Workflow: {wf_name}\n\n"
            f"Latest run: {status_emoji} **{status.upper()}**\n"
            f"Branch: {branch}\n"
            f"Commit: {commit}\n"
            f"By: {actor} at {created}\n"
            f"URL: {url}\n"
        )

        # Summary of recent runs
        if len(runs) > 1:
            output += f"\nRecent ({len(runs)} total): "
            recent = []
            for run in runs[:5]:
                s = run.get("conclusion", run.get("status", "?"))
                e = status_emoji.get(s, "?")
                recent.append(f"{e}{run.get('head_branch', '?')[:10]}")
            output += " | ".join(recent)

        return output

    def _runs(self, repo: str, limit: int) -> str:
        data, status = self._request("GET", f"/repos/{repo}/actions/runs?per_page={limit}")

        if "error" in data:
            return f"Could not get runs: {data['error']}"

        runs = data.get("workflow_runs", [])
        if not runs:
            return f"No workflow runs found for {repo}."

        status_emoji = {
            "success": "✓",
            "failure": "✗",
            "cancelled": "⊘",
            "in_progress": "◐",
            "queued": "○",
        }

        output = f"**Recent CI Runs: {repo}**\n\n"

        for run in runs:
            status = run.get("conclusion", run.get("status", "unknown"))
            emoji = status_emoji.get(status, "?")
            branch = run.get("head_branch", "unknown")
            commit = run.get("head_commit", {}).get("message", "No message")[:40]
            actor = run.get("actor", {}).get("login", "unknown")
            created = run.get("created_at", "")[:16]
            duration = "?"
            if run.get("updated_at") and run.get("created_at"):
                from datetime import datetime
                try:
                    start = datetime.fromisoformat(run["created_at"].replace("Z", "+00:00"))
                    end = datetime.fromisoformat(run["updated_at"].replace("Z", "+00:00"))
                    duration = int((end - start).total_seconds() / 60)
                    duration = f"{duration}m"
                except:
                    pass

            output += (
                f"{emoji} **{status.upper()}** | {branch}\n"
                f"   {commit}...\n"
                f"   By {actor} | {created} | {duration}\n\n"
            )

        return output

    def _trigger(self, repo: str, workflow: str, branch: str) -> str:
        # First get the workflow ID
        data, status = self._request("GET", f"/repos/{repo}/actions/workflows")

        if "error" in data:
            return f"Could not find workflows: {data['error']}"

        workflows = data.get("workflows", [])
        wf_id = None

        for wf in workflows:
            if wf.get("name", "").lower() == workflow.lower() or wf.get("id") == workflow:
                wf_id = wf["id"]
                break

        if not wf_id:
            return f"Workflow '{workflow}' not found. Available: {', '.join(w.get('name', '') for w in workflows[:5])}"

        # Dispatch the workflow
        dispatch_data, dispatch_status = self._request(
            "POST",
            f"/repos/{repo}/actions/workflows/{wf_id}/dispatches",
            json={"ref": branch},
        )

        if dispatch_status == 204:
            return f"Workflow '{workflow}' triggered on {branch}!"
        elif "error" in dispatch_data:
            return f"Could not trigger: {dispatch_data['error']}"
        else:
            return f"Trigger returned status {dispatch_status}"
