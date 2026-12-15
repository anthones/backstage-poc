// Run after installing the pinned LDAP package, or set DIRECTORY_LDAP_PACKAGE
// to its extracted 0.12.10 package directory. No network or real LDAP is used.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const Module = require('node:module');
const root = path.resolve(__dirname, '..');
process.env.NODE_PATH = path.join(root, 'backstage/node_modules');
Module._initPaths();
const ts = require('../backstage/node_modules/typescript');
const pkg = process.env.DIRECTORY_LDAP_PACKAGE || path.join(root,
  'backstage/node_modules/@backstage/plugin-catalog-backend-module-ldap');
assert.equal(JSON.parse(fs.readFileSync(path.join(pkg, 'package.json'))).version, '0.12.10');
const ldap = require(path.join(pkg, 'dist/ldap/read.cjs.js'));
const constants = require(path.join(pkg, 'dist/ldap/constants.cjs.js'));
const configs = require(path.join(pkg, 'dist/ldap/config.cjs.js'));
const vendor = require(path.join(pkg, 'dist/ldap/vendors.cjs.js')).AEDirVendor;
const errors = require('../backstage/node_modules/@backstage/errors');
function load(name) {
  const source = fs.readFileSync(path.join(root,
    'backstage/packages/backend/src/modules', name + '.ts'), 'utf8');
  const compiled = ts.transpileModule(source, {compilerOptions: {
    target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS,
  }}).outputText;
  const sandbox = {exports: {}, require(id) {
    if (id === '@backstage/backend-plugin-api') return {createBackendModule: x => x};
    if (id === '@backstage/errors') return errors;
    if (id === '@backstage/plugin-catalog-backend-module-ldap') return {
      ...ldap, ...constants, ldapOrgEntityProviderTransformsExtensionPoint: {},
    };
    if (id === '@backstage/plugin-auth-node') return {
      authProvidersExtensionPoint: {}, createOAuthProviderFactory: x => x,
    };
    if (id === '@backstage/plugin-auth-backend-module-oidc-provider') return {oidcAuthenticator: {}};
    throw new Error('Unexpected dependency ' + id);
  }};
  vm.runInNewContext(compiled, sandbox);
  return sandbox.exports;
}
const transforms = load('ldapDirectoryTransforms');
const resolver = load('oidcUidProvider').directoryUidResolver;
const uid = n => `00000000-0000-0000-0000-${String(n).padStart(12, '0')}`;
const alice = 'cn=AliceRealName,ou=users,dc=ntp,dc=local';
const bob = 'cn=BobRealName,ou=operators,dc=ntp,dc=local';
const groupDN = n => `cn=Group${n},ou=groups,dc=ntp,dc=local`;
const read = cfg => configs.readProviderConfigs(cfg);
async function main() {
  const {execFileSync} = require('node:child_process');
  const production = JSON.parse(execFileSync('python3', ['-c', `
import json, runpy
test = runpy.run_path('scripts/test_backstage_deployment.py')
print(json.dumps(test['release'].settings(test['values']())))
`], {cwd:root,encoding:'utf8'}));
  const {computePgPluginConfig} = require('../backstage/node_modules/@backstage/backend-defaults/dist/entrypoints/database/connectors/postgres.cjs.js');
  const {ConfigReader: PgConfigReader} = require('../backstage/node_modules/@backstage/config');
  const pool = computePgPluginConfig(new PgConfigReader(production.backend.database), 'catalog', 'backstage_plugin_');
  assert.deepEqual(pool.knexConfig.pool, {min:0,max:5});
  const {DefaultCatalogRulesEnforcer} = require('../backstage/node_modules/@backstage/plugin-catalog-backend/dist/ingestion/CatalogRules.cjs.js');
  const {ConfigReader: RulesConfigReader} = require('../backstage/node_modules/@backstage/config');
  const rules = DefaultCatalogRulesEnforcer.fromConfig(new RulesConfigReader(JSON.parse(
    fs.readFileSync(path.join(root, 'backstage/app-config.yaml'), 'utf8'))));
  assert.equal(rules.isAllowed({kind:'User'}, {type:'ldap',target:'//companyDirectory/cn%3DAlice'}), true);
  assert.equal(rules.isAllowed({kind:'Group'}, {type:'url',target:'https://git.company.test/repo/catalog.yaml'}), false);
  assert.equal(rules.isAllowed({kind:'User'}, {type:'ldap',target:'//unapproved/cn%3DAlice'}), false);
  // Real 0.12.10 parser + reader + reference resolver, with a fake transport.
  const {ConfigReader} = require('../backstage/node_modules/@backstage/config');
  const parsed = read(new ConfigReader({catalog: {providers: {ldapOrg: {test: {
    target: 'ldap://relay:1389', vendor: {dnAttributeName: 'dn', uuidAttributeName: 'entryUUID'},
    users: [{dn: 'people', options: {scope: 'sub'}, map: {rdn:'uid', name:'uid', memberOf:null}}],
    groups: [{dn: 'groups', options: {scope: 'sub'}, map: {rdn:'entryUUID', name:'entryUUID', members:'member', memberOf:null}}],
  }}}}}));
  const cfg = parsed[0];
  const entries = [
    {dn:groupDN(1), cn:'Directory admins', entryUUID:uid(3), member:[alice]},
    {dn:groupDN(2), cn:'Unique group', entryUUID:uid(4), uniqueMember:[`${bob}#'01'B`]},
    {dn:groupDN(3), cn:'POSIX group', entryUUID:uid(5), memberUid:['Alice', 'bob', 'not-in-scope']},
    {dn:groupDN(4), cn:'Parent group', entryUUID:uid(6), member:[groupDN(1)]},
  ];
  const client = {getVendor: async () => vendor, search: async base => ({searchEntries:
    base === 'people' ? [
      {dn:alice, uid:'Alice', cn:'Alice Real Name', entryUUID:uid(1)},
      {dn:bob, uid:'bob', cn:'Bob Real Name', entryUUID:uid(2)},
    ] : entries})};
  const result = await ldap.readLdapOrg(client, cfg.users, cfg.groups, cfg.vendor, {
    userTransformer: transforms.directoryUserTransformer,
    groupTransformer: transforms.directoryGroupTransformer,
  });
  const a = result.users.find(u => u.metadata.name === 'alice');
  const b = result.users.find(u => u.metadata.name === 'bob');
  assert.equal(a.metadata.namespace, 'corporate');
  assert.equal(a.spec.profile.email, undefined);
  assert.deepEqual(a.spec.memberOf, [`group:directory/${uid(3)}`, `group:directory/${uid(5)}`]);
  assert.deepEqual(b.spec.memberOf, [`group:directory/${uid(4)}`, `group:directory/${uid(5)}`]);
  assert.deepEqual(result.groups.find(g => g.metadata.name === uid(6)).spec.children,
    [`group:directory/${uid(3)}`]);
  assert.ok(result.groups.every(g => g.metadata.namespace === 'directory'));
  await assert.rejects(() => transforms.directoryUserTransformer(vendor, cfg.users[0],
    {dn:alice, uid:'invalid username'}));
  await assert.rejects(() => transforms.directoryGroupTransformer(vendor, cfg.groups[0],
    {dn:groupDN(1), cn:'Broken', entryUUID:'not-a-uuid'}));

  let selected;
  const context = {signInWithCatalogUser: async value => {selected=JSON.parse(JSON.stringify(value)); return {};}};
  const info = (claims={}, userinfo={}) => ({result:{fullProfile:{
    tokenset:{claims:()=>({sub:'subject',preferred_username:'Alice',...claims})},
    userinfo:{sub:'subject',preferred_username:'Alice',...userinfo},
  }}});
  await resolver(info(), context);
  assert.deepEqual(selected,{entityRef:{kind:'User',namespace:'corporate',name:'alice'}});
  await assert.rejects(() => resolver(info({}, {sub:'different'}), context), /subject/);
  await assert.rejects(() => resolver(info({}, {preferred_username:undefined}), context), /preferred_username/);
  await assert.rejects(() => resolver(info({preferred_username:'bob'}), context), /disagree/);
  await assert.rejects(() => resolver(info(), {signInWithCatalogUser:async()=>{throw new Error('not in catalog');}}), /not in catalog/);
  console.log('Directory modules: real 0.12.10 memberships/namespaces and UID resolver guards PASS');
}
main().catch(error => {console.error(error); process.exitCode=1;});
