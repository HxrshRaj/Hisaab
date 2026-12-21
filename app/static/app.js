"use strict";

// --- Small helpers used on every page -----------------------------------------

document.addEventListener("click", async (event) => {
  const copy = event.target.closest("[data-copy]");
  if (copy) {
    const input = document.getElementById(copy.dataset.copy);
    input.select();
    try {
      await navigator.clipboard.writeText(input.value);
      copy.textContent = "Copied";
    } catch {
      copy.textContent = "Press Ctrl+C";
    }
    setTimeout(() => (copy.textContent = "Copy"), 2000);
  }
  if (event.target.closest("[data-print]")) window.print();
});

document.addEventListener("submit", (event) => {
  const question = event.target.dataset.confirm;
  if (question && !window.confirm(question)) event.preventDefault();
});

document.querySelectorAll("[data-autosubmit]").forEach((field) => {
  field.addEventListener("change", () => field.form.requestSubmit());
});

// --- Invoice editor -----------------------------------------------------------
// Totals here are a preview, in whole paise (BigInt). The server works them out again on save.

function parseScaled(text, digits) {
  const match = /^(\d+)(?:\.(\d*))?$/.exec(text.replace(/[₹,\s]/g, ""));
  if (!match || (match[2] || "").length > digits) return null;
  return BigInt(match[1] + (match[2] || "").padEnd(digits, "0"));
}

function formatInr(paise) {
  const rupees = (paise / 100n).toString();
  const head = rupees.slice(0, -3).replace(/\B(?=(\d{2})+$)/g, ",");
  const grouped = head ? head + "," + rupees.slice(-3) : rupees;
  return "₹" + grouped + "." + (paise % 100n).toString().padStart(2, "0");
}

const editor = document.getElementById("editor");
if (editor) {
  const lines = document.getElementById("lines");
  const template = document.getElementById("line-template");
  const rate = document.getElementById("gst_rate");

  const recalculate = () => {
    let subtotal = 0n;
    for (const row of lines.rows) {
      const quantity = parseScaled(row.querySelector("[name=quantity]").value, 3);
      const price = parseScaled(row.querySelector("[name=unit_price]").value, 2);
      const valid = quantity !== null && price !== null;
      const amount = valid ? (quantity * price + 500n) / 1000n : 0n;
      row.querySelector("[data-amount]").textContent = valid ? formatInr(amount) : "–";
      subtotal += amount;
    }
    // Same rule as the server: another state or abroad (96) means IGST, otherwise CGST + SGST.
    const supplier = editor.dataset.supplierState || "";
    const gstinState = (editor.elements.client_gstin.value.trim().slice(0, 2).match(/^\d\d$/) || [""])[0];
    const place = editor.elements.place_of_supply.value || gstinState || editor.elements.client_state.value || supplier;
    const inter = rate.value !== "0" && (place === "96" || (supplier && place && place !== supplier));
    const half = (subtotal * BigInt(rate.value) + 100n) / 200n;
    const igst = (subtotal * BigInt(rate.value) + 50n) / 100n;
    const totals = inter
      ? { subtotal, cgst: 0n, sgst: 0n, igst, total: subtotal + igst }
      : { subtotal, cgst: half, sgst: half, igst: 0n, total: subtotal + 2n * half };
    for (const [name, value] of Object.entries(totals)) {
      document.querySelector(`[data-total=${name}]`).textContent = formatInr(value);
    }
    document.querySelectorAll("[data-gst]").forEach((row) => {
      row.hidden = rate.value === "0" || row.dataset.gst !== (inter ? "inter" : "intra");
    });
    document.querySelectorAll("[data-half]").forEach((el) => (el.textContent = Number(rate.value) / 2 + "%"));
    document.querySelectorAll("[data-full]").forEach((el) => (el.textContent = rate.value + "%"));
  };

  const addLine = () => {
    lines.append(template.content.cloneNode(true));
    lines.lastElementChild.querySelector("input").focus();
    recalculate();
  };

  document.getElementById("add-line")?.addEventListener("click", addLine);

  lines.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    const row = button.closest("tr");
    if ("remove" in button.dataset) {
      row.remove();
      if (!lines.rows.length) addLine();
    } else if (button.dataset.move === "up") {
      row.previousElementSibling?.before(row);
      button.focus();
    } else if (button.dataset.move === "down") {
      row.nextElementSibling?.after(row);
      button.focus();
    }
    recalculate();
  });

  editor.addEventListener("input", recalculate);
  editor.addEventListener("change", recalculate);

  // Choosing a different client swaps in that client's details.
  const clients = JSON.parse(document.getElementById("clients").textContent);
  const find = (name) => clients.find((c) => c.name.toLowerCase() === name.trim().toLowerCase());
  const nameField = document.getElementById("client_name");
  let current = find(nameField.value);
  nameField.addEventListener("change", () => {
    const chosen = find(nameField.value);
    if (chosen === current) return;
    if (chosen || current) {
      for (const field of ["email", "gstin", "address", "state"]) {
        editor.elements["client_" + field].value = chosen ? chosen[field] : "";
      }
    }
    current = chosen;
  });

  recalculate();
}
