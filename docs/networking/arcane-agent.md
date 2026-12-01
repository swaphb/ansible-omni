# Arcane Remote Agent

```mermaid
flowchart LR
  manager[Arcane Manager\nPangolin private resource]
  control[Pangolin dashboard / control endpoint]

  subgraph host[Omni host]
    subgraph ns[Network namespace of pangolin-client-arcane\nown bridge: omni-arcane-agent]
      cli[Pangolin CLI machine client\nTUN + DNS override]
      agent[arcane-agent]
    end
    sock[/var/run/docker.sock/]
    omni[Omni and optional Dex / Newt\nunchanged]
  end

  agent --- cli
  agent -->|manages containers| sock
  cli ==>|Pangolin client tunnel| manager
  control -.->|client ID + secret| cli
```

The agent shares the network namespace of its own Pangolin machine client, so
Arcane Manager traffic leaves only through the tunnel. The sidecar uses a
dedicated bridge network, separate from `omni-newt` and from the subnet
router, and nothing is published on the host. It works the same with Direct
and Newt modes and with either OIDC provider; Omni, Dex, and Newt are not
connected to this network.

Grant the agent's machine client access to the Arcane Manager private
resource in Pangolin, and use that resource's alias or address in
`omni_arcane_agent_manager_api_url`. The agent mounts the host Docker socket,
which is effectively root on the Omni host. See
[Optional Arcane Remote Agent](../../README.md#optional-arcane-remote-agent).

## Smoke test before production

The repository's CI and `scripts/validate-compose-variants.py` are static
checks. They render and parse the Compose project and run an Ansible syntax
check. They do not start containers, reach Pangolin, resolve the Manager
name, or enroll with Arcane. Run this checklist on the Omni host before
relying on the agent. Replace `arcane.internal` with the host name in
`omni_arcane_agent_manager_api_url`.

1. Private hostname resolution through the sidecar. The agent shares the
   sidecar's network namespace, so resolve from the sidecar container:

   ```sh
   docker exec omni-arcane-agent-pangolin getent hosts arcane.internal
   ```

   The name must resolve to the Pangolin private-resource address. If it
   does not, check the machine client's access to the resource and the
   `omni_arcane_agent_pangolin_override_dns` setting.
2. Environment online in Arcane. The environment created for the agent must
   show as online in the Manager UI. Check
   `docker logs arcane-agent` and `docker logs omni-arcane-agent-pangolin`
   for connection errors.
3. Enrollment. Confirm the enrollment token or agent API key was accepted:
   the environment stays online after `docker restart arcane-agent`, and
   the logs show no authentication errors.
4. Recovery after a sidecar restart:

   ```sh
   docker restart omni-arcane-agent-pangolin
   ```

   The agent shares the sidecar's network namespace. Confirm the
   environment returns to online without manual steps. If it does not,
   restart `arcane-agent` too and record that behavior in your runbook.

Also confirm that Omni and Dex are unaffected and that no port is published
for the agent services (`docker ps` shows no host port mappings for them).

## Docker socket access

The agent mounts `/var/run/docker.sock`. Access to that socket is effectively
root on the Omni host, so the trust boundary is the Arcane Manager and the
enrollment token.

A Docker socket proxy is a possible future option, not something this role
implements. Set expectations accordingly:

- A proxy filters by Docker API category (for example containers, images,
  exec, build, events) and by HTTP method, not by intent. If the agent is
  allowed to create containers (`POST` on the containers category), which
  Arcane management needs, a caller can still create a privileged container
  with a host bind mount. The proxy then adds little protection.
- Allowing the access Arcane management needs can still break features
  that depend on other categories, such as exec and terminal sessions,
  image builds, Compose operations, and the events stream. Which endpoints
  Arcane uses has not been verified here, so treat any proxy configuration as
  untested.
- A read-only proxy (`POST=0`) is the one case where the proxy is a real
  boundary, because nothing can be created or changed. The cost is that the
  agent becomes monitoring-only: no start, stop, deploy, or update from
  Arcane.
- In this design the agent runs in the Pangolin sidecar's network namespace
  with DNS override. A proxy container on another network would need a fixed
  IP address reachable from that namespace, or would have to join the same
  namespace, and the agent's Docker host setting would have to point at it
  instead of the socket.

Until a proxy is validated for your Arcane version, treat the Manager and
enrollment token as root-equivalent credentials for the Omni host.
