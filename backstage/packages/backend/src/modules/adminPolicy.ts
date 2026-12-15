import { coreServices, createBackendModule } from '@backstage/backend-plugin-api';
import type { UserInfoService } from '@backstage/backend-plugin-api';
import { AuthorizeResult } from '@backstage/plugin-permission-common';
import type { PolicyDecision } from '@backstage/plugin-permission-common';
import type { PermissionPolicy, PolicyQuery, PolicyQueryUser } from '@backstage/plugin-permission-node';
import { policyExtensionPoint } from '@backstage/plugin-permission-node/alpha';

export class AdminPolicy implements PermissionPolicy {
  constructor(
    private readonly userInfo: UserInfoService,
    private readonly adminUsers: string[],
    private readonly adminGroups: string[],
  ) {}

  async handle(request: PolicyQuery, user?: PolicyQueryUser): Promise<PolicyDecision> {
    // Backend authentication still guards API access. Service catalog reads
    // are needed before a person's sign-in identity can be resolved.
    if (request.permission.attributes.action === 'read') return { result: AuthorizeResult.ALLOW };
    if (!user) return { result: AuthorizeResult.DENY };
    const info = await this.userInfo.getUserInfo(user.credentials);
    const admin = this.adminUsers.includes(info.userEntityRef) ||
      info.ownershipEntityRefs.some(ref => this.adminGroups.includes(ref));
    return { result: admin ? AuthorizeResult.ALLOW : AuthorizeResult.DENY };
  }
}

export default createBackendModule({
  pluginId: 'permission',
  moduleId: 'company-admin-policy',
  register(reg) {
    reg.registerInit({
      deps: { policy: policyExtensionPoint, userInfo: coreServices.userInfo, config: coreServices.rootConfig },
      async init({ policy, userInfo, config }) {
        policy.setPolicy(new AdminPolicy(
          userInfo,
          config.getStringArray('companyAccess.adminUsers'),
          config.getStringArray('companyAccess.adminGroups'),
        ));
      },
    });
  },
});
