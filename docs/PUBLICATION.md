# Publication gate and maintained distribution

Connector 0.3.2 is the current reporting patch candidate for the combined
package; the public catalog pin is 0.3.1 at commit `1ef5b46c`. Preparing and
testing its source does not install it, restart services, publish a release, or
update the catalog.

Before a later publication request: retain source/runtime-specific test evidence,
run normal plugin validation/security review without overriding a blocked scan,
confirm real phone/pairing continuity and selected-profile reporting acceptance,
and review the observational private-runtime API compatibility risk.

After separate approval, build `scripts/build_release.py --sha <full-commit>
--output <directory>`, verify the archive/checksums and fresh-host retrieval, then
update the existing `plugin-catalog/hermes-fleet-connector.yaml` entry at the exact
published SHA/version. Disclose shared local snapshot storage, selected-profile
session reads, background publishers, in-process requirements and unsupported
hosted/multiplexed cases. Preserve the existing connector's broader operator-access
disclosure; reporting adds no control power.

One listing and one installed package. No self-updater, core patch, wildcard proxy,
isolation downgrade, new credentials, or new approval/control path. Public catalog
acceptance remains an upstream review decision. Installation, service restarts,
upload and publication are separate owner gates.

## 0.3.0 publication scope

The owner authorized connector publication and a catalog update on October 17,
2026. This release integrates the locally installed and validated source
50990a79bf650d2c54f3f705576e304b8c0f336d into public main history; publication
documentation is the only additional change. Local acceptance at that source
included 390 passing tests, normal plugin validation, source/archive secret scans,
and an existing paired iPhone reconnecting with nine healthy reporting processes.
That observation covered the local MacBook and idle reporting, not Linux, all
remote gateways, or active agent/delegation acceptance. The public CI matrix
provides separate OS/runtime evidence.

The connector retains broad operator access for paired phones; observational
reporting does not reduce that existing authority. It reads selected profiles'
session registries and stores shared local snapshots. Private registry imports
are compatibility risks and are disclosed for catalog review. The owner-only
local socket additionally supports explicit idle/retirement checks; these are
not phone or remote maintenance endpoints. No pairing records, credentials,
selected-profile consent, or live services are changed by publishing source.

## 0.3.1 dependency-compatibility scope

This patch widens only the connector's Uvicorn range to include Hermes' exact
`0.54.0` web-extra pin while retaining the previous `0.41.0` floor and an upper
bound below `0.55.0`. Hermes core dependencies are not changed. Release metadata,
tests and implementation-local compatibility notes are updated to 0.3.1. The
plugin-repository push does not update the Hermes core catalog; the exact catalog
SHA/version change remains a separate human-reviewed admission gate.

## 0.3.2 gateway session reporting scope

This patch fixes Live Operations reporting on Hermes 1.x gateways. The reporter
previously read only the legacy in-process sidecar registry, which is empty when
the gateway hosts chats in per-profile session authorities, so it published a
healthy snapshot with zero sessions during active work. The new read-only
gateway collector reads the enabled profiles' session authorities and active
subagents; legacy gateways and the existing schema/endpoint/auth/TLS contract are
unchanged. Its private read-only imports are disclosed: `gateway.run._gateway_runner_ref`,
`gateway.session_authorities.serving_authorities`, `gateway.session_live_listing.live_entries`,
`gateway.session_active_list._statuses`, `gateway.session_contract.SessionActor`,
`gateway.owner_identity.host_owner_subject`, `persistence.conversation.sessions.INTERNAL_LISTING_SOURCES`,
and `agent.subagents.registry` (fallback when `tools.delegate_tool_registry` is absent);
the legacy collector keeps `tui_gateway.server._sessions` and `_session_live_item`.
It requests only `session:read`, filters closed/internal/hidden/archived rows, and fails
closed on unreadable profile config or authority. The change was reproduced against
a disposable Hermes 1.0.8 gateway that reported its created live session. Catalog
admission and activation on the live host remain separate owner gates.
