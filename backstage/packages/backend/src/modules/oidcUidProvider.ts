import { createBackendModule } from '@backstage/backend-plugin-api';
import { AuthenticationError } from '@backstage/errors';
import {
  authProvidersExtensionPoint,
  createOAuthProviderFactory,
} from '@backstage/plugin-auth-node';
import type { OAuthAuthenticatorResult, SignInResolver } from '@backstage/plugin-auth-node';
import { oidcAuthenticator } from '@backstage/plugin-auth-backend-module-oidc-provider';
import type { OidcAuthResult } from '@backstage/plugin-auth-backend-module-oidc-provider';

export const directoryUidResolver: SignInResolver<OAuthAuthenticatorResult<OidcAuthResult>> = async (info, ctx) => {
  // The OIDC authenticator verifies the configured issuer, token and protocol
  // response before calling this resolver. No username comes from URL input.
  const { userinfo, tokenset } = info.result.fullProfile;
  const claims = tokenset.claims();
  const uid = userinfo.preferred_username;
  if (typeof claims.sub !== 'string' || userinfo.sub !== claims.sub) {
    throw new AuthenticationError('OIDC subject mismatch');
  }
  if (typeof uid !== 'string' || !/^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}$/.test(uid)) {
    throw new AuthenticationError('A directory-controlled preferred_username is required');
  }
  if (claims.preferred_username !== undefined && claims.preferred_username !== uid) {
    throw new AuthenticationError('OIDC username claims disagree');
  }
  return ctx.signInWithCatalogUser({
    entityRef: { kind: 'User', namespace: 'corporate', name: uid.toLowerCase() },
  });
};

export default createBackendModule({
  pluginId: 'auth',
  moduleId: 'openldap-uid-provider',
  register(reg) {
    reg.registerInit({
      deps: { providers: authProvidersExtensionPoint },
      async init({ providers }) {
        providers.registerProvider({
          providerId: 'oidc',
          factory: createOAuthProviderFactory({
            authenticator: oidcAuthenticator,
            signInResolver: directoryUidResolver,
          }),
        });
      },
    });
  },
});
