---
name: 'Sources and connectors'
summary: 'Delimited files, LDAP / Active Directory, Microsoft Entra ID, any JSON API, SCIM 2.0, Google Workspace and an HR feed — configured in a wizard, tested before they are saved.'
icon: plug
area: Connect
screenshot: 10-wizard-step5-review.png
screenshotAlt: 'Source wizard review step'
caption: 'A five-step wizard ends with Test configuration before anything is saved.'
what: 'Six connector types ship: **delimited files** you upload (CSV, TSV, XLSX), **LDAP / Active Directory** over plain LDAP, StartTLS or LDAPS with a read-only service account, **Microsoft Entra ID** through Microsoft Graph, a **generic Web API** connector for any REST API that returns JSON (five authentication types, five pagination strategies, a record path and a field map — no code), plus **SCIM 2.0**, **Google Workspace** and an **HR feed** template with Workday and SAP SuccessFactors presets.'
why: 'Identity governance starts with inventory. A tool that cannot reach your systems is a spreadsheet with opinions, so the connectors come first, and each one is tested in the wizard before a single row is written.'
docs:
  - label: 'Delimited file'
    href: 'https://github.com/ponofinlayson-web/simplified-iam/blob/main/docs/site/sources/delimited-file.mdx'
  - label: 'LDAP / AD'
    href: 'https://github.com/ponofinlayson-web/simplified-iam/blob/main/docs/site/sources/ldap.mdx'
  - label: 'Web API'
    href: 'https://github.com/ponofinlayson-web/simplified-iam/blob/main/docs/site/sources/web-api.mdx'
---

A five-step wizard — type → connection → schema and mapping → correlation → review and test — previews the parsed rows, runs correlation against existing identities and tests the connection with the credentials you typed. Sync is manual or scheduled, every run is recorded with its stats, and a **deletion guard** aborts a run before any write when too many accounts disappear.
