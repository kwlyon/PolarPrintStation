# Print completion emails on the Raspberry Pi

PolarPrintStation uses Microsoft Graph over HTTPS with OAuth 2.0 client credentials. The Pi gets its own access token and sends independently of Outlook. The endpoints are `login.microsoftonline.com` and `graph.microsoft.com` on TCP 443, using the Pi's existing internet route. Student notifications start disabled. Demo mode stays network-free.

## Ask UARK IT to authorize the app

UARK's public manual setup page lists settings for mail clients. It does not establish whether the UARK tenant allows a headless device to send through Graph, or permits a client secret for this deployment. Send the request through the [UARK IT Help Portal](https://its.uark.edu/communication-collaboration/office365/) before enabling the feature. [UARK manual email setup](https://its.uark.edu/communication-collaboration/email/exchange-manual-setup.php)

Request these items for **PolarPrintStation on the Physics Electronics Shop Raspberry Pi**.

1. Register a single-tenant confidential Microsoft Entra application in the university tenant. Ask IT whether it permits a short-lived application client secret for this station. The current release supports that credential type.
2. In Exchange Online, register the app's **enterprise application service principal** using the Application (client) ID and the enterprise application Object ID. The latter differs from the app registration Object ID.
3. Assign Exchange Application RBAC role **Application Mail.Send** with a resource scope that matches only the `eshop@uark.edu` mailbox. Verify that mailbox and an out-of-scope mailbox with `Test-ServicePrincipalAuthorization`. Ask IT to confirm there is no unscoped Entra **Mail.Send** grant for this app because Entra and Exchange grants are additive. No mailbox read permission is needed.
4. Verify that sending individual pickup notices to external student addresses is permitted. Ask for the **Directory (tenant) ID**, **Application (client) ID**, and the approved **client secret value** using IT's secure delivery channel. Request its expiration and rotation procedure.

[Microsoft Graph app-only authentication](https://learn.microsoft.com/en-us/graph/auth-v2-service) · [Microsoft Exchange Application RBAC](https://learn.microsoft.com/en-us/exchange/permissions-exo/application-rbac)

If IT requires a certificate or another transport, leave email disabled and obtain the approved integration requirements. The student print queue remains available. An Outlook password or MFA approval for the mailbox is separate from this application credential.

## Configure and test on the Pi

1. After installing the release, open a terminal as the station's desktop account. Create a private password for email administration.

   ```sh
   cd /data/Applications/PolarPrintStation
   .venv/bin/python -m polarprintstation.mail_transport --data-dir /data/Printing/PolarPrintStation
   ```

   The command can also reset that password. The Maintenance master password is public in the repository and does not authorize email administration. Keep students within the station UI. The station's OS account and anyone with administrative filesystem access can read the local app credential.

2. In PolarPrintStation, enter **Maintenance → Email Notifications**, then enter the private email administration password. Set the sender to `eshop@uark.edu`, keep or edit **UA Physics Electronics Shop**, and enter the two IDs and the approved secret. The secret field is write-only. Enter the secret **value**, not the portal's secret ID. Set the completion message, pickup instructions, and address retention period. Save with student notifications disabled.
3. Open **Delivery and test**, enter an address you control, and select **Send Test Email**. Confirm the message arrives and the details match the shop. **Accepted** means Microsoft Graph accepted the submission, and inbox delivery can still be affected by mail flow rules, filtering, or bounces. Test again with an external address you control if IT approved external delivery. [Graph sendMail](https://learn.microsoft.com/en-us/graph/api/user-sendmail)
4. Enable student emails and save. For a supervised checkout, submit a print with your own recipient address and observe a firmware-confirmed successful completion.

Keep the Pi's clock synchronized and its system `America/Chicago` zone data installed. Emails show Central Time, including the correct standard or daylight offset.

## Delivery, credentials and backups

- The print queue shows email status without the recipient. A job becomes eligible when the controller confirms successful completion under the station's existing identity and job attribution rules. An idle or unattributed legacy report, a staff reconciliation, and **Needs review** do not send an automatic notice.
- A separate worker sends one message at a time. Network failures before submission and throttling retry with backoff. When the station cannot determine whether Graph accepted a request, it records **Uncertain**. Check **Sent Items** before manually retrying an uncertain message. Deleting a queue entry removes its unsent notification, including attempts still acquiring authorization. Once a send request has started, a message already accepted by Microsoft cannot be recalled.
- Accepted, dismissed, canceled, failed-print, and ambiguous-print records no longer need the recipient. An undelivered address expires after the configured period from submission, 30 days by default. Failed **email delivery** can retain the recipient until dismissal or expiry so staff can retry. The station clears expired addresses while it is running. Recipient information appears in the submitted message and Microsoft 365's own mail records, which follow university policies.
- The station keeps the app secret and the email administration password verifier in mode-0600 files under `${XDG_CONFIG_HOME:-$HOME/.config}/polarprintstation`. The running process obtains access tokens in memory. The updater copies neither credential file into station data, backups or release folders. Re-enter the approved secret after moving to a different OS account or station data location. Rotate it through **New application secret**, then send an operator test and retire the old secret through IT.
- Managed backup snapshots include the protected SQLite database and can contain pending recipients that existed when the snapshot was taken. Restrict access to backups, treat exported snapshots as private, and age out old backup copies under the shop's data retention policy. Live expiry cannot erase an older backup. Avoid restoring a stale mail-enabled snapshot to a running station without first disabling emails and reviewing pending items against **Sent Items**. A managed rollback to pre-email software restores the schema-1 database snapshot, so email settings or jobs created after that snapshot will not appear in the restored copy. The existing rollback safeguards retain a separate backup of the newer data.
