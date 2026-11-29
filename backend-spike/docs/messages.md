# WebSocket chat

The message feature supports REST and WebSocket delivery through the same
service and repository layers. Persistence uses `public.messages` from the
canonical Supabase migration:

- `team_id` identifies the team.
- `room` is `team` or `private`.
- `(author_id, client_msg_id)` provides idempotency.
- RLS allows team messages to all members and private messages only to their
author.

## Connect

```text
ws://localhost:8000/v1/teams/{team_id}/messages/ws?room=team
```

Use a Supabase access token in the `Authorization` header when the client can
set WebSocket headers:

```text
Authorization: Bearer <access-token>
```

Browser clients that cannot set arbitrary WebSocket headers may use the
short-lived access token as `access_token` in the query string instead:

```text
ws://localhost:8000/v1/teams/{team_id}/messages/ws?room=team&access_token=<access-token>
```

Query-string tokens can appear in proxy/access logs, so the header form is
preferred. The server verifies the token with the same Supabase JWT verifier as
HTTP routes and checks membership under RLS before registering the socket.

## Client frame

The connection room is selected at connect time. Send JSON frames containing:

```json
{
  "body": "Halo tim",
  "client_msg_id": "client-generated-id"
}
```

`body` is 1 to 8000 characters and `client_msg_id` is 1 to 100 characters.
The server returns:

```json
{"type":"ready","team_id":"...","room":"team"}
```

New messages are broadcast as:

```json
{"type":"message","message":{"id":"...","team_id":"...","room":"team","author_id":"...","body":"Halo tim","client_msg_id":"...","created_at":"..."}}
```

Duplicate client IDs receive an acknowledgement without a second broadcast:

```json
{"type":"ack","message":{ },"duplicate":true}
```

Errors use `type=error`. Authentication or membership failures close the
connection with WebSocket code `1008`.

## Private room behavior

The current schema has no recipient column for private messages. Therefore a
private WebSocket room only delivers messages back to the authenticated author,
matching the existing RLS policy. A future direct-message feature should add a
recipient/conversation model and corresponding RLS before exposing peer-to-peer
private chat.
