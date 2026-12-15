// Offline policy behavior checks. Uses the installed Backstage TypeScript toolchain.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require('../backstage/node_modules/typescript');
const source = fs.readFileSync(path.join(__dirname,
  '../backstage/packages/backend/src/modules/adminPolicy.ts'), 'utf8');
const compiled = ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
}).outputText;
const sandbox = {
  exports: {},
  require(name) {
    if (name === '@backstage/backend-plugin-api') return {
      coreServices: {}, createBackendModule: definition => definition,
    };
    if (name === '@backstage/plugin-permission-common') return {
      AuthorizeResult: { ALLOW: 'ALLOW', DENY: 'DENY' },
    };
    if (name === '@backstage/plugin-permission-node/alpha') return { policyExtensionPoint: {} };
    throw new Error(`Unexpected runtime dependency ${name}`);
  },
};
vm.runInNewContext(compiled, sandbox);
const { AdminPolicy } = sandbox.exports;
async function main() {
  const policy = new AdminPolicy({
    getUserInfo: async credentials => ({ userEntityRef: credentials.ref, ownershipEntityRefs: credentials.groups }),
  }, [], ['group:directory/approved']);
  const request = action => ({ permission: { attributes: { action } } });
  const admin = { credentials: { groups: ['group:directory/approved'] } };
  const normal = { credentials: { groups: ['group:corporate/developers'] } };
  assert.equal((await policy.handle(request('read'))).result, 'ALLOW');
  for (const action of ['create', 'update', 'delete', undefined]) {
    assert.equal((await policy.handle(request(action))).result, 'DENY');
    assert.equal((await policy.handle(request(action), normal)).result, 'DENY');
    assert.equal((await policy.handle(request(action), admin)).result, 'ALLOW');
  }
  const expanded = new AdminPolicy({getUserInfo:async c=>({userEntityRef:c.ref,ownershipEntityRefs:c.groups})},
    ['user:corporate/operator'],['group:directory/approved-group']);
  assert.equal((await expanded.handle(request('update'),{credentials:{ref:'user:corporate/operator',groups:[]}})).result,'ALLOW');
  assert.equal((await expanded.handle(request('update'),{credentials:{ref:'user:corporate/normal',groups:['group:directory/approved-group']}})).result,'ALLOW');
  assert.equal((await expanded.handle(request('update'),{credentials:{ref:'user:corporate/normal',groups:['group:directory/ldap-admins']}})).result,'DENY');
  assert.equal((await policy.handle(request('update'), {credentials:{ref:'user:corporate/normal',groups:['group:corporate/ldap-admins']}})).result,'DENY');
  console.log('Production admin policy: service reads, normal-user denial and admin grants PASS');
}
main().catch(error => { console.error(error); process.exitCode = 1; });
