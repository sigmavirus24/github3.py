"""Tests for repository deployment environments."""

import datetime
import io
import json

import pytest
import requests

from github3 import exceptions
from github3.repos import deployment
from github3.repos import repo

from . import helper

url_for = helper.create_url_helper(
    "https://api.github.com/repos/octocat/Hello-World/environments"
)
name = "qa/日本 #1"
path = "qa%2F%E6%97%A5%E6%9C%AC%20%231"
environment = {
    "id": 42,
    "node_id": "EN_42",
    "name": name,
    "url": url_for(path),
    "html_url": "https://github.com/octocat/Hello-World/deployments/42",
    "created_at": "2024-01-10T00:00:00Z",
    "updated_at": "2024-01-11T00:00:00Z",
}


def response(data, status=200):
    """Build an HTTP response without contacting GitHub."""
    result = requests.Response()
    result.status_code = status
    result.raw = io.BytesIO(json.dumps(data).encode())
    return result


class TestRepositoryEnvironments(helper.UnitHelper):
    """Exercise the deployment environment endpoints on Repository."""

    described_class = repo.Repository
    example_data = helper.create_example_data_helper("repo_example")()

    def test_environments(self):
        """Follow next links, unpack each page and respect the limit."""
        self.session.has_auth.return_value = False
        first = response({"total_count": 3, "environments": [environment]})
        next_url = url_for() + "?page=2"
        first.headers["Link"] = f'<{next_url}>; rel="next"'
        other = dict(environment, name="prod", id=43, url=url_for("prod"))
        second = response(
            {"total_count": 3, "environments": [other, environment]}
        )
        self.session.get.side_effect = [first, second]

        results = list(self.instance.environments(number=2, etag="cached"))

        assert [env.name for env in results] == [name, "prod"]
        assert isinstance(results[0], deployment.Environment)
        assert results[0].protection_rules == []
        assert results[0].deployment_branch_policy is None
        assert results[0].can_admins_bypass is None
        args, kwargs = self.session.get.call_args_list[0]
        assert args == (url_for(),)
        assert kwargs["params"] == {"per_page": 2}
        assert kwargs["headers"] == {"If-None-Match": "cached"}
        assert self.session.get.call_args[0] == (next_url,)

    def test_environment(self):
        """Preserve protection rules and treat a name as one path segment."""
        self.session.has_auth.return_value = False
        rules = [{"type": "wait_timer", "wait_timer": 30}]
        policy = {"protected_branches": True, "custom_branch_policies": False}
        self.session.get.return_value = response(
            dict(
                environment,
                protection_rules=rules,
                deployment_branch_policy=policy,
                can_admins_bypass=False,
            )
        )

        env = self.instance.environment(name)

        self.session.get.assert_called_once_with(url_for(path))
        assert isinstance(env, deployment.Environment)
        assert env.session is self.session
        assert env.url == environment["url"]
        assert env.id == 42
        assert env.protection_rules == rules
        assert env.deployment_branch_policy == policy
        assert env.can_admins_bypass is False
        assert env.created_at == datetime.datetime(
            2024, 1, 10, tzinfo=datetime.timezone.utc
        )
        assert env.updated_at > env.created_at

    def test_create_environment(self):
        """Leave optional protection settings out of a name-only PUT."""
        self.session.put.return_value = response(environment)
        env = self.instance.create_or_update_environment(name)
        self.session.put.assert_called_once_with(url_for(path), json={})
        assert isinstance(env, deployment.Environment)
        assert env.name == name

    def test_update_environment(self):
        """Preserve explicit zero, false and null options in the request."""
        self.session.put.return_value = response(environment)
        options = {
            "wait_timer": 0,
            "prevent_self_review": False,
            "reviewers": [{"type": "Team", "id": 82}],
            "deployment_branch_policy": None,
        }
        self.instance.create_or_update_environment(name, **options)
        self.session.put.assert_called_once_with(url_for(path), json=options)

    def test_invalid_policy(self):
        """Pass policy validation errors through to the caller."""
        self.session.put.return_value = response({"message": "Invalid"}, 422)
        options = {
            "reviewers": None,
            "deployment_branch_policy": {
                "protected_branches": True,
                "custom_branch_policies": True,
            },
        }
        with pytest.raises(exceptions.UnprocessableEntity):
            self.instance.create_or_update_environment(name, **options)
        self.session.put.assert_called_once_with(url_for(path), json=options)

    def test_delete_environment(self):
        """Return False only for a missing environment on repeat deletion."""
        self.session.delete.side_effect = [
            response(None, 204),
            response(None, 404),
            response({"message": "Forbidden"}, 403),
        ]
        assert self.instance.delete_environment(name) is True
        self.session.delete.assert_called_once_with(url_for(path))
        assert self.instance.delete_environment(name) is False
        with pytest.raises(exceptions.ForbiddenError):
            self.instance.delete_environment(name)

    def test_invalid_names(self):
        """Avoid targeting a different resource after URL normalization."""
        for invalid in ("", ".", ".."):
            with pytest.raises(ValueError):
                self.instance.delete_environment(invalid)
        self.session.delete.assert_not_called()

    def test_writes_require_authentication(self):
        """Reject anonymous changes before sending a request."""
        self.session.has_auth.return_value = False
        with pytest.raises(exceptions.AuthenticationFailed):
            self.instance.create_or_update_environment(name)
        with pytest.raises(exceptions.AuthenticationFailed):
            self.instance.delete_environment(name)
        self.session.put.assert_not_called()
        self.session.delete.assert_not_called()
