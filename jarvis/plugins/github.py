"""
jarvis/plugins/github.py - GitHub integration for issues, PRs, and notifications.

Setup:
  1. Create a Personal Access Token at: https://github.com/settings/tokens
  2. Add GITHUB_TOKEN and GITHUB_USERNAME to .env
  3. Optionally install gh CLI for enhanced features: https://cli.github.com

Features:
  - Search and browse issues/PRs
  - Create new issues
  - Get notifications
  - Check CI/CD status
  - Manage labels and assignments
"""
from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timedelta
from typing import Any

import requests

from ..core.plugin import Plugin
from ..core.config import cfg

logger = logging.getLogger("jarvis.github")

GITHUB_API = "https://api.github.com"
HEADERS = {"Accept": "application/vnd.github.v3+json"}

# Rate limit tracking
_rate_limit_remaining = 60
_rate_limit_reset = 0


def _check_rate_limit():
    """Check if we're within GitHub API rate limits."""
    global _rate_limit_remaining, _rate_limit_reset

    if _rate_limit_remaining <= 0 and _rate_limit_reset > datetime.now().timestamp():
        raise Exception("GitHub API rate limit exceeded. Please wait before making more requests.")

    return True


class GitHubPlugin(Plugin):
    name = "github"

    def __init__(self):
        self.token = os.getenv("GITHUB_TOKEN", "").strip()
        self.username = os.getenv("GITHUB_USERNAME", "").strip()
        self.headers = HEADERS.copy()
        if self.token:
            self.headers["Authorization"] = f"token {self.token}"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "github_search_issues",
                "description": "Search GitHub issues and pull requests across repositories or within a specific repo.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Search query, e.g. 'is:issue is:open bug' or 'repo:owner/repo is:pr'",
                        },
                        "repo": {
                            "type": "string",
                            "description": "Optional specific repository in 'owner/repo' format",
                        },
                        "limit": {
                            "type": "integer",
                            "description": "Maximum number of results to return",
                            "default": 5,
                        },
                    },
                },
            },
            {
                "name": "github_get_issue",
                "description": "Get details of a specific GitHub issue or pull request.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "repo": {
                            "type": "string",
                            "description": "Repository in 'owner/repo' format",
                        },
                        "issue_number": {
                            "type": "integer",
                            "description": "Issue or PR number",
                        },
                    },
                    "required": ["repo", "issue_number"],
                },
            },
            {
                "name": "github_create_issue",
                "description": "Create a new GitHub issue in a repository. Requires confirmation.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "repo": {
                            "type": "string",
                            "description": "Repository in 'owner/repo' format",
                        },
                        "title": {
                            "type": "string",
                            "description": "Issue title",
                        },
                        "body": {
                            "type": "string",
                            "description": "Issue description/body (optional)",
                        },
                        "labels": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "List of label names to add",
                        },
                        "assignee": {
                            "type": "string",
                            "description": "GitHub username to assign (optional)",
                        },
                        "confirm": {
                            "type": "boolean",
                            "description": "Must be true to create the issue",
                            "default": False,
                        },
                    },
                    "required": ["repo", "title"],
                },
            },
            {
                "name": "github_list_notifications",
                "description": "List your GitHub notifications. Shows mentions, assignments, and review requests.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "all": {
                            "type": "boolean",
                            "description": "Include notifications you've already seen",
                            "default": False,
                        },
                        "limit": {
                            "type": "integer",
                            "description": "Maximum notifications to return",
                            "default": 10,
                        },
                    },
                },
            },
            {
                "name": "github_my_prs",
                "description": "List your open pull requests across repos or in a specific repo.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "repo": {
                            "type": "string",
                            "description": "Optional specific repository",
                        },
                        "state": {
                            "type": "string",
                            "enum": ["open", "closed", "all"],
                            "default": "open",
                        },
                    },
                },
            },
            {
                "name": "github_repo_info",
                "description": "Get information about a repository (stats, recent activity, open issues).",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "repo": {
                            "type": "string",
                            "description": "Repository in 'owner/repo' format",
                        },
                    },
                    "required": ["repo"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        if not self.token:
            return "GitHub not configured. Add GITHUB_TOKEN to .env. Get a token at https://github.com/settings/tokens"

        _check_rate_limit()

        match tool_name:
            case "github_search_issues":
                return self._search(
                    args.get("query", ""),
                    args.get("repo"),
                    args.get("limit", 5),
                )
            case "github_get_issue":
                return self._get_issue(
                    args["repo"],
                    args["issue_number"],
                )
            case "github_create_issue":
                return self._create_issue(
                    args["repo"],
                    args["title"],
                    args.get("body", ""),
                    args.get("labels", []),
                    args.get("assignee"),
                    args.get("confirm", False),
                )
            case "github_list_notifications":
                return self._list_notifications(
                    args.get("all", False),
                    args.get("limit", 10),
                )
            case "github_my_prs":
                return self._my_prs(
                    args.get("repo"),
                    args.get("state", "open"),
                )
            case "github_repo_info":
                return self._repo_info(args["repo"])
        return "Unknown GitHub command."

    def _request(self, method: str, endpoint: str, **kwargs) -> tuple[dict | list, int]:
        """Make an authenticated GitHub API request. Returns (data, status_code)."""
        global _rate_limit_remaining, _rate_limit_reset

        url = f"{GITHUB_API}{endpoint}"
        try:
            response = requests.request(
                method,
                url,
                headers=self.headers,
                timeout=15,
                **kwargs,
            )

            # Update rate limit info
            _rate_limit_remaining = int(response.headers.get("X-RateLimit-Remaining", 60))
            _rate_limit_reset = int(response.headers.get("X-RateLimit-Reset", 0))

            if response.status_code == 200:
                return response.json(), response.status_code
            elif response.status_code == 404:
                return {"error": "Not found"}, response.status_code
            elif response.status_code == 403:
                return {"error": "Rate limit exceeded or forbidden"}, response.status_code
            elif response.status_code == 401:
                return {"error": "Invalid or expired GitHub token"}, response.status_code
            else:
                return {"error": response.text[:200]}, response.status_code

        except requests.Timeout:
            return {"error": "GitHub API request timed out"}, 408
        except Exception as e:
            logger.exception("GitHub API error")
            return {"error": str(e)}, 500

    def _search(self, query: str, repo: str | None, limit: int) -> str:
        if not query and not repo:
            return "Please specify a search query or repository."

        if repo:
            search_query = f"repo:{repo} {query}".strip()
        else:
            search_query = query

        data, status = self._request(
            "GET",
            f"/search/issues?q={requests.utils.quote(search_query)}&per_page={limit}",
        )

        if "error" in data:
            return f"GitHub search failed: {data['error']}"

        items = data.get("items", [])
        if not items:
            return f"No results found for '{search_query}'."

        output = f"Found {data.get('total_count', 0)} results (showing {len(items)}):\n\n"

        for item in items[:limit]:
            item_type = "PR" if "pull_request" in item else "Issue"
            state = item.get("state", "unknown")
            labels = [l["name"] for l in item.get("labels", [])[:3]]
            labels_str = f" [{', '.join(labels)}]" if labels else ""

            output += f"[#{item['number']}] {item['title']}\n"
            output += f"   {item_type} | {state} | {item['user']['login']}{labels_str}\n"
            output += f"   {item['html_url']}\n\n"

        return output

    def _get_issue(self, repo: str, issue_number: int) -> str:
        data, status = self._request("GET", f"/repos/{repo}/issues/{issue_number}")

        if "error" in data:
            return f"Failed to get issue: {data['error']}"

        state = data.get("state", "unknown")
        labels = [l["name"] for l in data.get("labels", [])]
        assignees = [a["login"] for a in data.get("assignees", [])]

        output = f"**{data['title']}** (#{issue_number})\n"
        output += f"Repository: {repo}\n"
        output += f"State: {state}\n"
        output += f"Author: {data['user']['login']}\n"

        if labels:
            output += f"Labels: {', '.join(labels)}\n"
        if assignees:
            output += f"Assignees: {', '.join(assignees)}\n"

        output += f"\n{data.get('body', 'No description')[:500]}"

        if data.get('body') and len(data.get('body', '')) > 500:
            output += "...\n\n"
        else:
            output += "\n"

        output += f"\nURL: {data['html_url']}"

        # Add PR info if applicable
        if "pull_request" in data:
            pr = data["pull_request"]
            output += f"\nPR | {pr.get('merged_at', 'not merged')} | {pr.get('mergeable_state', '')}"

        return output

    def _create_issue(
        self,
        repo: str,
        title: str,
        body: str,
        labels: list[str],
        assignee: str | None,
        confirm: bool,
    ) -> str:
        if not title:
            return "Please specify an issue title."

        # Validate repo format
        if not re.match(r"^[\w-]+/[\w-]+$", repo):
            return f"Invalid repository format '{repo}'. Use 'owner/repo' format."

        preview = (
            f"Ready to create issue in **{repo}**:\n\n"
            f"**Title:** {title}\n"
        )

        if body:
            preview += f"**Body:** {body[:100]}{'...' if len(body) > 100 else ''}\n"

        if labels:
            preview += f"**Labels:** {', '.join(labels)}\n"

        if assignee:
            preview += f"**Assignee:** {assignee}\n"

        if not confirm:
            preview += "\nSay 'yes' to confirm creating this issue."
            return preview

        # Create the issue
        payload = {"title": title, "body": body, "labels": labels}
        if assignee:
            payload["assignees"] = [assignee]

        data, status = self._request(
            "POST",
            f"/repos/{repo}/issues",
            json=payload,
        )

        if "error" in data:
            return f"Failed to create issue: {data['error']}"

        return (
            f"Issue created successfully!\n\n"
            f"**#{data['number']}:** {data['title']}\n"
            f"URL: {data['html_url']}"
        )

    def _list_notifications(self, all: bool, limit: int) -> str:
        # GitHub notifications API
        params = f"?all={str(all).lower()}&per_page={limit}"
        data, status = self._request("GET", f"/notifications{params}")

        if "error" in data:
            return f"Failed to get notifications: {data['error']}"

        if not data:
            return "No new notifications! You're all caught up."

        output = f"You have {len(data)} notification(s):\n\n"

        for notif in data[:limit]:
            notif_type = notif.get("subject", {}).get("type", "Unknown")
            title = notif.get("subject", {}).get("title", "No title")[:60]
            repo = notif.get("repository", {}).get("full_name", "Unknown")
            reason = notif.get("reason", "")

            output += f"[{notif_type}] {title}\n"
            output += f"   Repo: {repo} | Reason: {reason}\n\n"

        return output

    def _my_prs(self, repo: str | None, state: str) -> str:
        if repo:
            endpoint = f"/repos/{repo}/pulls?state={state}&per_page=20"
        else:
            # Search for user's PRs across repos
            query = f"author:{self.username} is:pr is:{state}"
            data, status = self._request(
                "GET",
                f"/search/issues?q={requests.utils.quote(query)}&per_page=20",
            )

            if "error" in data:
                return f"Failed to get PRs: {data['error']}"

            items = [i for i in data.get("items", []) if "pull_request" in i]

            if not items:
                return f"No {state} PRs found."

            output = f"Your {state} pull requests:\n\n"
            for pr in items[:10]:
                output += f"[#{pr['number']}] {pr['title']}\n"
                output += f"   Repo: {pr['repository_url'].split('/')[-2:]}\n"
                output += f"   {pr['html_url']}\n\n"

            return output

        # Direct repo query
        data, status = self._request("GET", endpoint)

        if "error" in data:
            return f"Failed to get PRs: {data['error']}"

        if not data:
            return f"No {state} PRs in {repo}."

        output = f"{state.capitalize()} PRs in {repo}:\n\n"
        for pr in data[:10]:
            draft = " [DRAFT]" if pr.get("draft") else ""
            output += f"[#{pr['number']}] {pr['title']}{draft}\n"
            output += f"   By: {pr['user']['login']} | "
            output += f"Comments: {pr.get('comments', 0)} | "
            output += f"Commits: {pr.get('commits', 0)}\n"
            output += f"   {pr['html_url']}\n\n"

        return output

    def _repo_info(self, repo: str) -> str:
        data, status = self._request("GET", f"/repos/{repo}")

        if "error" in data:
            return f"Failed to get repo info: {data['error']}"

        stars = data.get("stargazers_count", 0)
        forks = data.get("forks_count", 0)
        open_issues = data.get("open_issues_count", 0)
        language = data.get("language", "Unknown")
        description = data.get("description", "No description")

        # Get recent commits
        commits_data, _ = self._request("GET", f"/repos/{repo}/commits?per_page=5")
        recent_activity = ""
        if isinstance(commits_data, list) and commits_data:
            recent_activity = "\nRecent commits:\n"
            for commit in commits_data[:3]:
                msg = commit.get("commit", {}).get("message", "No message")
                msg = msg.split("\n")[0][:60]  # First line, truncate
                author = commit.get("commit", {}).get("author", {}).get("name", "Unknown")
                recent_activity += f"  - {msg} ({author})\n"

        output = (
            f"**{repo}**\n"
            f"{description}\n\n"
            f"Stars: {stars:,} | Forks: {forks:,} | Open Issues: {open_issues}\n"
            f"Language: {language}\n"
            f"URL: {data.get('html_url', '')}\n"
            f"Default Branch: {data.get('default_branch', 'main')}\n"
            f"Created: {data.get('created_at', '')[:10]}\n"
            f"Last push: {data.get('pushed_at', '')[:10]}\n"
            f"{recent_activity}"
        )

        return output
