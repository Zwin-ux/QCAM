# Create Projects private preview

Sign in to keep a private copy of the dimensions from a single `.qpart`. A file you choose stays in your browser until you review the dimensions and press **Save to my inbox**. Your account holds up to 100 parts. Use non-confidential examples while testing.

1. Download `model.qpart` from Discord, ChatGPT or another MCP host. In Create, use **Export → Create · Editable part**.
2. In the preview, sign in and select that file. Check all dimensions in mm before saving.
3. Select **Download** on a saved part. In Create, choose **File → Open part** to rebuild it locally. The file itself is unencrypted.
4. **Remove** asks for confirmation and removes only that account copy. Other downloads remain. Sign out before leaving a shared computer.

The inbox stores an account ID, item ID, position, dimensions and time. There is no automatic upload, channel link, model storage or prompt history. A saved copy contains one revision. Use a local `.createproject` to keep the full history. Both creating parts and opening files work without an account.

## Start a preview

Use Node 26. With the **Create-Projects** artifact from a successful [preview check](https://github.com/Zwin-ux/QCAM/actions/workflows/projects.yml), unzip it and run the following in its folder. Use the public HTTPS Auth URL for an isolated development branch. Never supply a Postgres connection string, token or client secret.

```sh
CREATE_AUTH_URL="https://<endpoint>.neonauth.<cell>.<region>.aws.neon.tech/neondb/auth" node server.mjs
```

Open [localhost:5173](http://localhost:5173/). The preview server listens on loopback and serves fixed assets. The browser talks directly to the matching Neon Auth and Data API endpoints. Google is the default test provider. Set `CREATE_PROVIDERS=github,google` only after configuring both providers on that branch.

To build from source in `projects/`, run `npm install --ignore-scripts` then `npm run build`. The runtime uses Neon’s managed Auth and PostgREST client. esbuild bundles it locally. PGlite runs temporary Postgres tests and jsdom exercises the form. Run `QCAM_PYTHON="$(command -v python3)" npm test` from a repository checkout. Chrome coverage also uses the pinned Playwright install from `connector/tests` as in the workflow.

## Backend

Use a dedicated database with managed Better Auth and the Neon Data API. Disable default grants and email/password sign-in. Expose only the public schema, limit responses to 100 rows and set the preview origin to `http://localhost:5173`. Apply [001_inbox.sql](001_inbox.sql) once in a transaction on a fresh branch and refresh the API schema cache. The database enforces per-account access using the authenticated subject and rejects unrecognized fields. Removing a managed identity cascades to its saved copies. Configure recovery and retention before using real designs.

For a rollback, stop the preview and revoke inbox access before inspecting a restored branch. Preserve the table and user data. Test schema changes on a separate branch.

**Release requirements.** [Neon’s shared Google client](https://neon.com/docs/auth/guides/setup-oauth) is for team development. For a public release register your own OAuth clients, configure the provider callback URLs and exact HTTPS origins, disable localhost on production and complete the [production checklist](https://neon.com/docs/auth/production-checklist). Test two real accounts, revocation and recovery before inviting users. Sign-out closes the browser session. A previously issued access token can remain valid until expiry.
