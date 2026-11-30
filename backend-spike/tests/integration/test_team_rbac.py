from __future__ import annotations

import pytest

pytestmark = pytest.mark.integration


async def test_team_creation_seeds_default_roles(client, make_team):
    team_id, [leader] = await make_team("Leader")

    response = await client.get(f"/v1/teams/{team_id}/roles", headers=leader.h)

    assert response.status_code == 200, response.text
    roles = {role["slug"]: role for role in response.json()["items"]}
    assert set(roles) == {"leader", "member"}
    assert roles["leader"]["is_system"] is True
    assert roles["member"]["is_system"] is True
    assert "role.manage" in roles["leader"]["permissions"]
    assert "role.manage" not in roles["member"]["permissions"]


async def test_member_cannot_manage_team_or_roles(client, make_team):
    team_id, [_leader, member] = await make_team("Leader", "Member")

    team_response = await client.patch(
        f"/v1/teams/{team_id}",
        headers=member.h,
        json={"name": "Changed by member"},
    )
    role_response = await client.post(
        f"/v1/teams/{team_id}/roles",
        headers=member.h,
        json={"name": "Auditor", "slug": "auditor", "permission_slugs": ["team.read"]},
    )

    assert team_response.status_code == 403
    assert role_response.status_code == 403


async def test_last_leader_cannot_be_removed(client, make_team):
    team_id, [leader] = await make_team("Leader")

    response = await client.delete(f"/v1/teams/{team_id}/members/{leader.id}", headers=leader.h)

    assert response.status_code == 409
