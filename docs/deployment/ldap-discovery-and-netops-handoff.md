# LDAP discovery and NetOps handoff

Use this worksheet after receiving access to the company's self-hosted LDAP
Account Manager (LAM). It supplies the inputs for the
[LDAP-only Kiwi deployment](deploy_debian.md) and, separately, the
[Backstage identity integration](ldap-authentication.md).

Confirmed by the operator on 3 December 2026: the directory is **OpenLDAP,
without Samba4**, uses self-signed certificate chains, and an LDAPS search from
the VPS with verification bypassed returned `inetOrgPerson` entries under
`dc=ntp,dc=local`, using discovery bind DN `cn=admin,dc=ntp,dc=local`.
The shared hostname/port are treated as redacted; `99999` cannot be a real TCP port.
Subsequent application checks confirmed UID lookup to
`cn=<firstname><lastname>,ou=users,dc=ntp,dc=local`, successful personal-password
bind, Kiwi sign-in/session acceptance and page/static responses. These do not
establish standards-compliant certificate validation or every account-lock rule.

Reported 9 December: the non-correctable legacy CA was believed to affect both
LDAPS and Backstage/Keycloak HTTPS. **Corrected by the live check on 13 December:**
the loopback Caddy HTTPS listener serves a leaf issued by its own local CA.
Strict curl validation against
`/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt` returned HTTP 200;
its subject/issuer are `CN=Caddy Local Authority - 2026 ECC Root`. The earlier
HTTPS pin file contained a different `CA:TRUE` certificate (`CN=local`), causing
curl error 90. Use Caddy root trust for this listener; other endpoints require
their own evidence. The legacy LDAPS defect remains unconfirmed and unchanged.
The [Backstage resume guide](backstage-openldap-resume.md) retains the peer-pinned
LDAP relay and private same-host OIDC recipe; it now supports strict HTTPS CA
verification for the proven Caddy chain. It requires no CA reissuance or AWS.

Directory administrators' personal UIDs/group location are still to be confirmed;
they are not visible under the previously inspected user/group OUs. Prepare
explicit personal UIDs or a readable `member`/`uniqueMember`/`memberUid` group,
including an additional search base if necessary. A special `cn=admin,...` bind
DN may have no person account and is not itself an application login. Both
resume guides describe explicit application grants and revocation. The older
standard-CA probe below is a reference path, not a prerequisite for this PoC.

## What a hostname can tell you

**The LAM hostname alone is insufficient to configure either application.**
LAM is a web administration interface that connects to a directory server.
Its HTTPS address can differ from the LDAP endpoint, directory namespace and
user login domain. [LAM architecture](https://www.ldap-account-manager.org/static/doc/manual/ch01s03.html).

| Information | Discoverable from a hostname? |
| --- | --- |
| Host IP addresses or aliases | Usually, through DNS; this identifies a host, not its LDAP configuration |
| Candidate LDAP/domain-controller hosts | Sometimes, through published SRV records for a **confirmed directory DNS domain** |
| LDAP transport, approved endpoint and VPS access | Need confirmation or a connection test; a working LAM page does not prove the VPS/container can connect |
| User/group search bases and LDAP schema | Need directory entries, server-profile settings or NetOps |
| Username/bind format and AD UPN domain | Need confirmation; do not derive these from the LAM URL or server DNS suffix |
| Application access group/filter and disabled-user policy | NetOps/application-owner decision; DNS cannot supply it |
| Trusted LDAP CA chain, bind-account rights and secrets | Obtain through the approved NetOps channel; the LAM website's certificate is not proof of LDAP CA trust |
| Existing OIDC provider/client for Backstage | Separate identity-service information; LAM access does not establish it |

DNS names that resemble `ldap`, `dc`, or `ad` are clues, not a schema or
authentication contract. Likewise, `dc=company,dc=example` cannot safely be
inferred from a web hostname.

## Inspect LAM without changing entries

The available view is **Users / Groups / Tools**. Start with read-only inspection:

1. Open your own account or the agreed pilot under **Users**. If raw attributes
   are not visible, use **Tools → Tree view**. Record its full DN,
   `objectClass` values, and whichever of `uid`, `sAMAccountName`, and
   `userPrincipalName` actually exist. Avoid copying password attributes/hashes.
2. Open the intended application access group under **Groups**. Record its DN,
   object classes, and membership attribute (`member`, `uniqueMember`, or
   `memberUid`). Check whether the user also has `memberOf`.
3. If accessible, open **LAM configuration → Edit server profile**. Under
   **General settings**, inspect the LDAP server address and TLS mode. Under
   **Account types**, inspect the user/group LDAP suffixes. These settings may
   require a separate profile password; ask NetOps for the values if unavailable.

LAM documents these connection and suffix fields in its
[server-profile settings](https://www.ldap-account-manager.org/static/doc/manual/ch03s02.html),
and exposes directory entries through its
[tree view](https://www.ldap-account-manager.org/static/doc/manual/ch05s07.html).

Do not change the directory's server profile or create application groups just
to discover the configuration. Agree the intended group and pilot membership
with NetOps first. A profile may use an address local to the LAM server, such as
`localhost`; request the endpoint reachable from the application VPS.

### Interpret the attributes before choosing application settings

| Observed attributes | Implication to confirm |
| --- | --- |
| `sAMAccountName`, `userPrincipalName`, AD user object classes | AD or Samba AD is a candidate; confirm product and UPN bind domain |
| `uid`, `inetOrgPerson`, possibly `posixAccount` | LDAP-style user schema; do not apply the AD UPN formatter without checking |
| User has `memberOf` | A user-entry membership filter may be usable; confirm direct/nested membership semantics |
| Group has `memberUid`, but user has no `memberOf` | A user-entry `memberOf` filter is unsuitable; a group lookup or an approved directory-side membership mechanism is needed |

A DN's shape alone does not prove the directory product. The current Kiwi
templates explicitly target **OpenLDAP over LDAPS**, based on the operator's
confirmation; they do not perform automatic directory detection.
The username formatter, attribute mapping, TLS mode and eligibility filter may
all need adjustment after this inspection.

## Optional network discovery

These commands run in Bash on the VPS and make read-only DNS/LDAP queries.
Replace examples with confirmed names; the public LAM product homepage is not
your self-hosted server address.

```bash
LAM_HOST='lam.company.example'
dig +short A "$LAM_HOST"
dig +short AAAA "$LAM_HOST"
dig +short CNAME "$LAM_HOST"
```

For a **known AD DNS domain**, published service records can identify candidate
controllers:

```bash
DIRECTORY_DNS_DOMAIN='company.example'
dig +short SRV "_ldap._tcp.$DIRECTORY_DNS_DOMAIN"
dig +short SRV "_ldap._tcp.dc._msdcs.$DIRECTORY_DNS_DOMAIN"
```

These require access to the relevant DNS view, often through the company VPN.
Missing records do not prove LDAP is absent, and an SRV response on port 389
does not establish StartTLS availability, LDAPS access, or application rights.
[Microsoft DNS discovery specification](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-adts/7fcdce70-5205-44d6-9c3a-260e616a2f04).

Once NetOps confirms an LDAPS endpoint and supplies its CA chain, an optional
Root DSE query can reveal directory naming contexts:

```bash
sudo apt install -y ldap-utils
LDAP_URL='ldaps://directory.company.example:636'
LDAP_CA_FILE='/PATH/TO/VERIFIED-LDAP-CA.pem'
LDAPTLS_REQCERT=demand LDAPTLS_CACERT="$LDAP_CA_FILE" \
  ldapsearch -LLL -x -H "$LDAP_URL" -o nettimeout=5 -l 10 \
  -b '' -s base '(objectClass=*)' \
  namingContexts defaultNamingContext supportedLDAPVersion vendorName vendorVersion
```

The Root DSE is server metadata, queried with an empty base DN. Anonymous access
may be restricted and some attributes may be omitted. If authentication is
required, ask NetOps for the approved read-only identity and use `-D 'BIND_DN'
-W` to prompt for its password, rather than putting a password in a command.
Returned naming contexts are directory suffixes, not necessarily the approved
user search base or application access scope.
[Root DSE reference](https://docs.redhat.com/en/documentation/red_hat_directory_server/12/html/configuration_and_schema_reference/assembly_root-dse-attributes_config-schema-reference-title).

A successful host query still needs a test from the application's container
network. Keep certificate validation enabled in both places. Do not reuse a
privileged LAM administrator's credentials as the application bind account.

## Fill-in integration worksheet

Keep this file in version control as the non-secret integration record. Use
redacted pilot examples if the repository has a wider audience; never record
passwords, password hashes, private keys, session tokens or client secrets.
Record a secret-manager reference when a secret is needed.

| Field | Confirmed value | Source / owner |
| --- | --- | --- |
| Self-hosted LAM HTTPS URL | TBD | NetOps |
| Directory product/version | OpenLDAP, no Samba4; version TBD | Operator / NetOps |
| Application-reachable LDAP endpoint | TBD | NetOps |
| LDAPS or mandatory StartTLS | LDAPS used successfully with certificate verification bypassed | Operator's VPS search |
| Required VPN, DNS and firewall route | TBD | NetOps |
| User search base | `dc=ntp,dc=local`; narrower production scope TBD | Operator's VPS search / NetOps |
| Pilot DN and object classes | `inetOrgPerson`; personal DN TBD | Operator's search / LAM user view |
| Login username attribute | TBD | User attributes + NetOps |
| Exact user-bind format | TBD | NetOps |
| AD UPN domain, if applicable | Not applicable to this OpenLDAP deployment | Operator |
| Application access-group DN | TBD | NetOps / application owner |
| Group membership attribute | TBD | LAM group/tree view |
| User `memberOf` available? | TBD | LAM user/tree view |
| Direct or nested membership rule | TBD | NetOps |
| Approved disabled/eligible-user filter | TBD | NetOps |
| Can users read their own profile? | TBD | NetOps + bind test |
| Dedicated read-only reader needed? | TBD; secret reference only | NetOps |
| Trusted CA certificate location/fingerprint | Self-signed chain; verified certificate/fingerprint TBD | Operator / NetOps |
| Existing OIDC issuer, if any | TBD | Identity owner; for Backstage |
| Host/container connectivity tested | TBD | VPS operator |
| Pilot sign-in, denial and offboarding checked | TBD | VPS operator + NetOps |

### Message to send NetOps

> I can access LAM's Users/Groups/Tools interface. To connect Kiwi TCMS, please
> confirm the directory product, VPS-reachable LDAPS endpoint (or mandatory
> StartTLS), trusted CA chain, user search base, username/bind format, approved
> access group and membership/disabled-user rules. Can users bind and read their
> own profiles, or is a dedicated read-only search account needed? Please also
> confirm the required DNS/VPN/firewall path from our Docker containers. For
> Backstage, is there an existing LDAP-backed OIDC provider we should use?

## Apply confirmed values

For Kiwi, map the approved endpoint/base/user-DN template/filter to `LDAP_URL`,
`LDAP_SEARCH_BASE`, `LDAP_USER_DN_TEMPLATE`, and `LDAP_REQUIRED_FILTER` in
`/srv/kiwitcms/.env`, and pass them into the web container as described in the
[deployment guide](deploy_debian.md#exact-files-and-values-to-change).
The current example uses `inetOrgPerson`, `uid`, and an explicitly confirmed
user-DN template. `uid` and the example parent OU are not yet discovered facts.
The helper's package path is `tcms.kiwi_auth.ldap`; remove the old AD UPN formatter.
Keep the established LDAP-only/no-SMTP/no-email-activation policy.

For Backstage, use the confirmed directory through an existing OIDC identity
provider or the [documented Keycloak path](ldap-authentication.md).
LAM access supplies directory-management access; it does not itself complete
either application's authentication integration.
