"""Verify local release selection, HTTPS and private OIDC discovery; print no secrets."""
import json
from urllib.parse import urlsplit
from common import CONFIG, STATE, output, read_env, require_root
from release import verify


def main():
    require_root()
    values = read_env()
    path = (STATE / 'current').resolve(strict=True)
    verify(path)
    manifest = json.loads((path / 'manifest.json').read_text())
    for service in ('backstage', 'keycloak', 'ldap-relay', 'postgres'):
        identity = output('/usr/local/sbin/backstage-compose', 'ps', '-q', service)
        item = json.loads(output('docker', 'inspect', identity))[0]
        if item['Image'] != manifest['images'][service] or not item['State']['Running']:
            raise ValueError('Service is not running its selected release image: ' + service)
        if item['State'].get('OOMKilled'):
            raise ValueError('Service was OOM-killed: ' + service)
        if service == 'backstage':
            if item['Config']['Cmd'][-2:] != ['--config', '/etc/backstage/app-config.runtime.yaml']:
                raise ValueError('Backstage is not loading its runtime configuration')
            mount = next(m for m in item['Mounts'] if m['Destination'] == '/etc/backstage/app-config.runtime.yaml')
            if mount['Source'] != str(path / 'app-config.runtime.yaml'):
                raise ValueError('Backstage runtime mount does not match the active release')
    origin = values['BACKSTAGE_ORIGIN']
    public = urlsplit(origin)
    for resource in ('/', '/sso/realms/backstage/.well-known/openid-configuration'):
        status = output('curl', '-q', '--noproxy', '*', '--silent', '--show-error', '--max-time', '30',
                        '--cacert', str(CONFIG / 'certs/caddy-root.crt'), '--connect-to',
                        f'{public.hostname}:{public.port or 443}:127.0.0.1:443',
                        '--output', '/dev/null', '--write-out', '%{http_code}', origin + resource)
        if status != '200':
            raise ValueError('Unexpected HTTPS status for ' + resource + ': ' + status)
    metadata = json.loads(output('/usr/local/sbin/backstage-compose', 'exec', '-T', 'backstage', 'node', '-e', '''
fetch('http://keycloak:8080/sso/realms/backstage/.well-known/openid-configuration')
  .then(async r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); console.log(JSON.stringify(await r.json())); })
  .catch(e => { console.error(e.message); process.exit(1); });
'''))
    if metadata['issuer'] != origin + '/sso/realms/backstage':
        raise ValueError('OIDC issuer does not match the public realm')
    if not metadata['authorization_endpoint'].startswith(origin + '/sso/'):
        raise ValueError('OIDC browser authorization URL is not public HTTPS')
    for key in ('token_endpoint', 'userinfo_endpoint', 'jwks_uri'):
        if not metadata[key].startswith('http://keycloak:8080/sso/'):
            raise ValueError('OIDC backchannel is not using the private service URL: ' + key)
    print('PASS: selected images/config, public HTTPS trust and private OIDC discovery')
    print('Still verify personal sign-in, ordinary/admin authorization and real repository reads in the browser')


if __name__ == '__main__':
    main()
