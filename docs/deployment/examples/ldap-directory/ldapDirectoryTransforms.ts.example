import { createBackendModule } from '@backstage/backend-plugin-api';
import { InputError } from '@backstage/errors';
import {
  defaultGroupTransformer,
  defaultUserTransformer,
  LDAP_RDN_ANNOTATION,
  ldapOrgEntityProviderTransformsExtensionPoint,
} from '@backstage/plugin-catalog-backend-module-ldap';
import type {
  GroupTransformer,
  UserTransformer,
} from '@backstage/plugin-catalog-backend-module-ldap';

const uidPattern = /^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}$/;
const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export const directoryUserTransformer: UserTransformer = async (vendor, config, entry) => {
  const values = vendor.decodeStringAttribute(entry, 'uid') ?? [];
  if (values.length !== 1 || !uidPattern.test(values[0])) {
    throw new InputError('LDAP user must have one UID suitable for a Backstage entity name');
  }
  const entity = await defaultUserTransformer(vendor, config, entry);
  if (entity) {
    entity.metadata.name = values[0].toLowerCase();
    entity.metadata.namespace = 'corporate';
    entity.metadata.annotations = {
      ...entity.metadata.annotations,
      [LDAP_RDN_ANNOTATION]: values[0].toLowerCase(),
    };
  }
  return entity;
};

export const directoryGroupTransformer: GroupTransformer = async (vendor, config, entry) => {
  const uuids = vendor.decodeStringAttribute(entry, 'entryUUID') ?? [];
  if (uuids.length !== 1 || !uuidPattern.test(uuids[0])) {
    throw new InputError('LDAP group must have one readable entryUUID');
  }
  // In 0.12.10 the provider reads map.members AFTER this transformer returns.
  // DN references also cover nested groups. UID references are fully qualified
  // so a filtered-out UID cannot accidentally resolve to a group's CN alias.
  const members = new Set(vendor.decodeStringAttribute(entry, 'member') ?? []);
  for (const value of vendor.decodeStringAttribute(entry, 'uniqueMember') ?? []) {
    members.add(value.replace(/#'[01]*'B$/i, ''));
  }
  for (const value of vendor.decodeStringAttribute(entry, 'memberUid') ?? []) {
    if (!uidPattern.test(value)) throw new InputError('Invalid memberUid in LDAP group');
    members.add(`user:corporate/${value.toLowerCase()}`);
  }
  entry.member = [...members];
  const entity = await defaultGroupTransformer(vendor, config, entry);
  if (entity) {
    entity.metadata.name = uuids[0].toLowerCase();
    entity.metadata.namespace = 'directory';
    entity.spec.type = 'ldap';
  }
  return entity;
};

export default createBackendModule({
  pluginId: 'catalog',
  moduleId: 'openldap-directory-transforms',
  register(reg) {
    reg.registerInit({
      deps: { transforms: ldapOrgEntityProviderTransformsExtensionPoint },
      async init({ transforms }) {
        transforms.setUserTransformer(directoryUserTransformer);
        transforms.setGroupTransformer(directoryGroupTransformer);
      },
    });
  },
});
