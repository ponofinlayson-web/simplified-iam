---
id: where-does-my-data-go
question: Where does my data go?
group: Security
order: 2
---

Nowhere. The app runs on your server, reads your directories over the network you give it, and stores everything in its own database volume. There is **no telemetry, no usage reporting and no licence check**; the only outbound traffic is what you configure (LDAP/LDAPS to the directory, HTTPS to Graph or a Web API, SMTP to your relay).

This website is a static site with no cookies, no analytics and no third-party requests — see [Privacy](/privacy).
