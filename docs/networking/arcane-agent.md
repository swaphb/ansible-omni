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
