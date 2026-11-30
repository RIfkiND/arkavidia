# Team management and RBAC

## Schema decision

`Arkavidia.sql` is the deployed base schema and contains global `roles`,
`permissions`, `role_permissions`, and `user_roles` tables, while team
membership uses the `member_role` enum. Global role uniqueness cannot support
independent custom roles per team. The migration
`20261130000000_team_rbac.sql` upgrades those existing tables with mandatory
team ownership and creates any missing RBAC tables.

`memberships.role` remains the compatibility field for `lead`/`member`. The
normalized `user_roles` assignment is the source for custom permissions.

For the deployed database, apply:

```text
supabase/migrations/Arkavidia.sql
supabase/migrations/20261130000000_team_rbac.sql
```

The RBAC migration deliberately fails if `public.roles` already contains rows
with `team_id IS NULL`. Those rows cannot be safely assigned to a team without
a product decision, so they must be migrated before applying this change.

The local Docker Compose setup continues to use the canonical local baseline
plus the RBAC migration for the existing integration environment.

## Default roles

Every created team receives idempotently:

- `leader`: all seeded permissions, assigned to the creator.
- `member`: `team.read` and `member.read`, assigned to invitees.

Seeded permissions:

```text
team.read
team.update
member.read
member.manage
invite.manage
role.assign
role.manage
```

The team creator is also represented as `memberships.role = 'lead'`, preserving
existing checks and RLS helper behavior.

## Routes

```text
POST   /v1/teams
GET    /v1/teams
PATCH  /v1/teams/{team_id}
GET    /v1/teams/{team_id}/members
DELETE /v1/teams/{team_id}/members/{target_id}
PATCH  /v1/teams/{team_id}/members/{target_id}/role
POST   /v1/teams/{team_id}/invites
POST   /v1/invites/{token}/accept
GET    /v1/teams/{team_id}/roles
POST   /v1/teams/{team_id}/roles
PATCH  /v1/teams/{team_id}/roles/{role_id}
DELETE /v1/teams/{team_id}/roles/{role_id}
```

All mutations validate the authenticated principal, team membership, team
ownership of role IDs, and leader/permission authorization server-side. Built-in
roles cannot be edited or deleted. A role cannot be deleted while assigned, and
the last leader cannot be removed.
