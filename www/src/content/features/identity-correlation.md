---
name: "Identity correlation"
summary: "Ordered attribute rules link every account to one identity; authoritative sources create identities with attribute mappings and transforms."
icon: fingerprint
area: Govern
screenshot: 13-source-detail-correlation.png
screenshotAlt: "Source correlation tab"
caption: "Ordered rules, first match wins; uncorrelated accounts sit in a worklist."
what: "Accounts from every source are linked to a **single identity** by ordered attribute criteria (email, login, employee id — first match wins, case-insensitive by default). An **identity profile** says which sources are authoritative and maps account attributes to identity attributes, with lower / upper / trim transforms and profile priority. A manager can be set and locked by hand so sync keeps it."
why: "One person, six accounts. Without correlation you certify the same access five times and still miss the service account nobody owns. Correlation is what turns a list of accounts into a list of people."
docs:
  - label: "Correlation"
    href: "https://github.com/ponofinlayson-web/simplified-iam/blob/main/docs/site/identities/correlation.mdx"
  - label: "Authoritative profiles"
    href: "https://github.com/ponofinlayson-web/simplified-iam/blob/main/docs/site/identities/profiles.mdx"
  - label: "Accounts & entitlements"
    href: "https://github.com/ponofinlayson-web/simplified-iam/blob/main/docs/site/identities/accounts-entitlements.mdx"
---

Rules run in order on every sync; uncorrelated accounts land in a worklist instead of being guessed at, and an admin can link or unlink by hand. **Authoritative precedence** is a drag-and-drop list of sources with a live impact preview: the top source supplies all attributes, and Apply order recomputes every affected identity in one step. Each attribute shows its **provenance** — which source supplied it.
