# Company Backstage

The [Backstage production guide](docs/deployment/backstage.md) is the single source
of truth for application code, LDAP/OIDC, releases, operation and cleanup.

This repository is the guide-authoring workspace. The VPS application repository
is separate. Read the guide beside SSH and create/edit each file manually with
`nano`; no source transfer, archive, synchronization or Git pull is required.
The guide includes the exact desired file manifest and what to commit afterwards.

Application source is under `backstage/`; production companions are under
`deploy/backstage/`. Example services, fictional catalog data and the old deployment
overlays have been retired. Historical architecture proposals are context, not
runtime instructions.

Kiwi is a separate sibling application on the VPS. Its existing
[deployment notes](docs/deployment/deploy_debian.md),
[LDAP notes](docs/deployment/kiwitcms-ldap.md) and
[administrator checklist](docs/deployment/ldap-admin-checklist.md) remain for its
next consolidation. Preserve its running stack and legacy LDAP relay. Helpers in
`docs/deployment/examples/` are retained for that transition; the new Backstage
runtime does not import or execute them.
