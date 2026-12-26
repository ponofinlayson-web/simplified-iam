---
id: saml-sso
question: What about SAML / SSO for the admin UI?
group: Security
order: 1
---

No SAML. Single sign-on today is **Microsoft Entra ID (OIDC)**: authorization-code flow with PKCE, an httpOnly signed state cookie, and an ID token verified for signature, issuer, audience, expiry and nonce before a session is created, with claim-based identity resolution and optional auto-provisioning.

Directory users can also sign in with **pass-through authentication** against LDAP / Active Directory: the app resolves the DN with the service account and binds as the user. The bootstrap admin always signs in locally. SAML is demand-driven and not selected for the current roadmap.
