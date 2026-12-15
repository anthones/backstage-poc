import { createApp } from '@backstage/frontend-defaults';
import catalogPlugin from '@backstage/plugin-catalog/alpha';
import { navModule } from './modules/nav';
import { companySignIn } from './modules/companySignIn';

export default createApp({
  features: [catalogPlugin, navModule, companySignIn],
});
