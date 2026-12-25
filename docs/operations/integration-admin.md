# Integration admin

The site settings Job creates one Desk user that holds only `Farmer App Integration Admin`.

It can edit: `OAN IAM Service`, `OAN Farmer App Settings`, `Email Account` (read, write, create).

It can only read: the upstream services table, IAM endpoint URLs, and the IAM fields that decide trusted tokens and roles (`application`, `client_id`, `provider_id`, `default_roles`). It cannot create or delete those records.

The role also reads, writes and creates `Email Account`, to set up outgoing and incoming mail. No field of it is
locked, so whoever holds the role can point mail at another server and receive the password reset links sent
through it. Give it only to a trusted, named person.

|          |                                                                        |
| -------- | ---------------------------------------------------------------------- |
| Username | `integration-admin` (`integrationAdmin.username`)                      |
| Email    | `integration-admin@farmer-app.oan.internal` (`integrationAdmin.email`) |
| Password | generated into Secret `farmer-app-integration-admin`, key `password`   |

```bash
kubectl -n farmer-app get secret farmer-app-integration-admin -o jsonpath='{.data.password}' | base64 -d
```

To bring your own password, create a Secret with key `password` and name it in
`integrationAdmin.existingSecret`.

- The Job never changes the password or email of an existing user. Change them in the Desk; the Secret
  then holds only the first password.
- The placeholder email receives no mail, so password reset needs a real address first.
- Creating the user turns on **Allow Login using User Name** in System Settings.
- Anyone who can grant this role, in Frappe or in the Keycloak client, can use it to give others the same
  access.

Helm values and Secrets that the site settings Job writes still overwrite desk edits on every upgrade.
