---
id: which-directories
question: Which directories and systems can it connect to?
group: Directories and data
order: 0
---

Six connector types: **delimited files** (CSV, TSV, XLSX you upload), **LDAP / Active Directory** over plain LDAP, StartTLS or LDAPS with a read-only service account, **Microsoft Entra ID** through Microsoft Graph (users, groups, memberships and app-role assignments), a **generic Web API** connector for any REST API that returns JSON — five authentication types and five pagination strategies, configured rather than coded — plus **SCIM 2.0** (generic read) and **Google Workspace** (Directory API) sources and an **HR feed** template on the Web API connector with Workday and SAP SuccessFactors presets.

The connector pack (SCIM 2.0, Google Workspace, the HR feed) shipped in 1.5.0, along with delta aggregation for Entra and LDAP; the other four types ship in the current release.
