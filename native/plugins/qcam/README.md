# Create Mill review

Check a design, a CAM coverage study or a virtual mill result from your existing assistant. This plugin can explain counts and identify a feature or program line to inspect. The original geometry and program stay in Create Mill.

## Set up

Use the Create Mill desktop preview on the same Mac as your local chat and a maintained Node.js release with Node 18 or later APIs. Review the source and install **qcam@qcam-local** through your client. No API key or npm install is needed in the plugin. Start a fresh local chat.

1. In Create Mill, open a review. Select **Code → Share review → Show data** to see exactly what can be read.
2. For a single question, choose **Copy summary** and paste into your chat. To let local tools read the counts, choose **Share for 10 minutes**.
3. Ask “What should I check first?” The `qcam_review` tool reads one shared summary. The `qcam_compare` tool compares two supplied summaries. It cannot establish that they describe the same part or setup.
4. Choose **Show feature** or **Show line** in Create Mill to inspect an issue. Choose **Stop sharing counts** to end new reads.

Any application running as the same local account can read or imitate an active grant. The plugin uses a local socket and starts no internet connection. Your chat provider may receive and retain what you share. Pasted or copied results can persist. Do not share confidential information.

Coverage applies only to the recognized features and stated assumptions. Results cannot establish physical clearance, complete machining, machine compatibility or a safe program. The plugin cannot edit the model, post a program or operate equipment.
