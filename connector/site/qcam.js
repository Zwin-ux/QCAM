"use strict";

const address = document.getElementById("mcp-address");
const copy = document.getElementById("copy-address");
const status = document.getElementById("copy-status");

if (address && copy && status) {
  copy.hidden = false;
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(address.textContent.trim());
      status.textContent = "MCP server address copied.";
      copy.textContent = "Copied";
    } catch {
      address.focus();
      const range = document.createRange();
      range.selectNodeContents(address);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      status.textContent = "Address selected. Use your browser’s copy command.";
      copy.textContent = "Copy address";
    }
  });
}
