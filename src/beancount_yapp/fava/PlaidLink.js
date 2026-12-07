// @ts-check
// Page script for the PlaidLink Fava extension (see link.py for the endpoints).

const PLAID_LINK_JS = "https://cdn.plaid.com/link/v2/stable/link-initialize.js";

/** @type {Promise<any> | null} */
let plaidLoaded = null;

/** Load Plaid's Link SDK, which must come from Plaid's CDN. */
function loadPlaid() {
  if (!plaidLoaded) {
    plaidLoaded = new Promise((resolve, reject) => {
      // @ts-ignore
      if (window.Plaid) {
        // @ts-ignore
        resolve(window.Plaid);
        return;
      }
      const script = document.createElement("script");
      script.src = PLAID_LINK_JS;
      // @ts-ignore
      script.onload = () => resolve(window.Plaid);
      script.onerror = () => {
        plaidLoaded = null;
        reject(new Error(`Could not load Plaid Link from ${PLAID_LINK_JS}`));
      };
      document.head.append(script);
    });
  }
  return plaidLoaded;
}

/**
 * Throw if an endpoint answered with a problem object.
 * @param {any} res
 */
function check(res) {
  if (res && typeof res === "object" && "detail" in res && "status" in res) {
    throw new Error(res.detail);
  }
  return res;
}

/**
 * Create an element with text and attributes.
 * @param {string} tag
 * @param {string | null} [text]
 * @param {Record<string, string>} [attrs]
 */
function el(tag, text, attrs = {}) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  return node;
}

/** @param {any} account */
function accountLabel(account) {
  const mask = account.mask ? ` ••${account.mask}` : "";
  return `${account.name}${mask}`;
}

/** @param {string} name */
function suggestProfile(name) {
  return (
    name
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 64) || "plaid"
  );
}

/** @param {any} balances */
function formatBalance(balances) {
  if (!balances || balances.current == null) return "";
  if (balances.iso_currency_code) {
    try {
      const style = { style: "currency", currency: balances.iso_currency_code };
      return new Intl.NumberFormat(undefined, style).format(balances.current);
    } catch {
      // An unknown currency code: fall through to the plain form.
    }
  }
  const currency = balances.iso_currency_code || balances.unofficial_currency_code || "";
  return `${balances.current} ${currency}`.trim();
}

/**
 * Flatten a Plaid object into label/value rows for a details list: nested
 * objects become dotted labels, lists of scalars are joined, and unset (null
 * or empty) fields are left out.
 * @param {any} value
 * @param {string} [prefix]
 * @returns {[string, string][]}
 */
function flatten(value, prefix = "") {
  if (value == null || value === "") return [];
  if (Array.isArray(value)) {
    if (!value.length) return [];
    if (value.every((v) => v == null || typeof v !== "object")) {
      return [[prefix, value.filter((v) => v != null).join(", ")]];
    }
    return value.flatMap((v, i) => flatten(v, `${prefix}[${i}]`));
  }
  if (typeof value === "object") {
    return Object.entries(value).flatMap(([k, v]) => flatten(v, prefix ? `${prefix}.${k}` : k));
  }
  return [[prefix, String(value)]];
}

/**
 * A definition list of every field Plaid set on an object.
 * @param {any} value
 * @param {string[]} [skip] top-level fields to leave out
 */
function detailsList(value, skip = []) {
  const list = el("dl", null, { class: "yapp-details" });
  const fields = Object.fromEntries(
    Object.entries(value ?? {}).filter(([k]) => !skip.includes(k)),
  );
  for (const [label, text] of flatten(fields)) {
    list.append(el("dt", label));
    const dd = el("dd");
    dd.append(el("code", text));
    list.append(dd);
  }
  return list;
}

/** @param {any} ctx Fava's extension context, with `ctx.api` for the endpoints. */
function page(ctx) {
  const root = document.querySelector(".yapp-plaid");
  if (!root) return;
  const items = /** @type {HTMLElement} */ (root.querySelector("#yapp-items"));
  const message = /** @type {HTMLElement} */ (root.querySelector("#yapp-message"));
  const environment = /** @type {HTMLElement} */ (root.querySelector("#yapp-environment"));
  const configError = /** @type {HTMLElement} */ (root.querySelector("#yapp-config-error"));
  const saveForm = /** @type {HTMLFormElement} */ (root.querySelector("#yapp-save"));
  /** @type {string | null} */
  let publicToken = null;

  /**
   * @param {string} text
   * @param {boolean} [error]
   */
  function say(text, error = false) {
    message.textContent = text;
    message.className = error ? "yapp-error" : "yapp-ok";
  }

  /** @param {unknown} e */
  function fail(e) {
    say(e instanceof Error ? e.message : String(e), true);
  }

  /**
   * Open Plaid Link with a token from the server.
   * @param {Record<string, unknown>} request
   * @param {(publicToken: string, metadata: any) => void} onSuccess
   */
  async function openLink(request, onSuccess) {
    const [Plaid, res] = await Promise.all([
      loadPlaid(),
      ctx.api.post("link_token", request).then(check),
    ]);
    const handler = Plaid.create({
      token: res.link_token,
      onSuccess(/** @type {string} */ token, /** @type {any} */ metadata) {
        handler.destroy();
        onSuccess(token, metadata);
      },
      onExit(/** @type {any} */ err) {
        handler.destroy();
        if (err) say(`Plaid Link: ${err.display_message || err.error_message}`, true);
      },
    });
    handler.open();
  }

  /** @param {string[]} products */
  function linkNew(products) {
    say("");
    openLink({ products }, (token, metadata) => {
      publicToken = token;
      const institution = metadata.institution?.name ?? "institution";
      const accounts = (metadata.accounts ?? []).map(accountLabel).join(", ");
      /** @type {HTMLElement} */ (saveForm.querySelector("[data-yapp-institution]")).textContent =
        institution;
      /** @type {HTMLElement} */ (saveForm.querySelector("[data-yapp-accounts]")).textContent =
        accounts || "no accounts";
      const input = /** @type {HTMLInputElement} */ (saveForm.elements.namedItem("profile"));
      input.value = suggestProfile(institution);
      saveForm.hidden = false;
      input.focus();
    }).catch(fail);
  }

  /**
   * @param {string} profile
   * @param {boolean} accountSelection
   */
  function update(profile, accountSelection) {
    say("");
    openLink({ update_profile: profile, account_selection: accountSelection }, () => {
      say(`Updated the connection for ${profile}.`);
      refreshItem(profile);
    }).catch(fail);
  }

  /** @param {string} profile */
  async function remove(profile) {
    const question =
      `Remove ${profile} from Plaid? This disconnects the institution, stops billing for it ` +
      "and deletes its access token. It can't be undone.";
    if (!window.confirm(question)) return;
    try {
      check(await ctx.api.post("remove", { profile }));
      say(`Removed ${profile}.`);
      root?.querySelector(`section[data-profile="${CSS.escape(profile)}"]`)?.remove();
    } catch (e) {
      fail(e);
    }
  }

  /** @param {any} summary */
  function renderItem(summary) {
    const section = el("section", null, { "data-profile": summary.profile });
    const item = summary.item ?? {};
    const institution = summary.institution ?? {};
    const title = el("h4", summary.profile);
    const institutionName = item.institution_name || institution.name;
    if (institutionName) title.append(` — ${institutionName}`);
    if (institution.logo) {
      const logo = el("img", null, {
        src: `data:image/png;base64,${institution.logo}`,
        alt: "",
        class: "yapp-logo",
      });
      title.prepend(logo);
    }
    section.append(title);

    const status = el("p");
    if (summary.error) {
      const err = summary.error;
      status.className = "yapp-error";
      const text = String(err.display_message || err.error_message || err.error_code);
      status.textContent = /[.!?]$/.test(text) ? text : `${text}.`;
      if (summary.needs_update) status.append(" Use Update to reconnect.");
    } else {
      status.className = "yapp-ok";
      const updated = summary.status?.transactions?.last_successful_update;
      status.textContent = updated ? `Connected; last updated ${updated}.` : "Connected.";
    }
    if (item.consent_expiration_time) {
      status.append(` Consent expires ${item.consent_expiration_time}.`);
    }
    section.append(status);

    if (summary.accounts.length) {
      const table = el("table");
      const head = el("tr");
      for (const h of ["", "Account", "Type", "Balance", "Account id"]) head.append(el("th", h));
      table.append(el("thead"));
      table.tHead?.append(head);
      const body = el("tbody");
      for (const a of summary.accounts) {
        const row = el("tr");
        const toggle = el("button", "▸", {
          type: "button",
          class: "yapp-toggle",
          "aria-expanded": "false",
          "aria-label": `Details for ${accountLabel(a)}`,
        });
        const toggleCell = el("td");
        toggleCell.append(toggle);
        row.append(toggleCell);
        row.append(el("td", accountLabel(a)));
        row.append(el("td", [a.type, a.subtype].filter(Boolean).join(" / ")));
        row.append(el("td", formatBalance(a.balances), { class: "num" }));
        const id = el("td");
        id.append(el("code", a.account_id));
        row.append(id);
        const detailsRow = el("tr", null, { class: "yapp-details-row" });
        detailsRow.hidden = true;
        const detailsCell = el("td", null, { colspan: "5" });
        detailsCell.append(detailsList(a));
        detailsRow.append(detailsCell);
        toggle.addEventListener("click", () => {
          detailsRow.hidden = !detailsRow.hidden;
          toggle.textContent = detailsRow.hidden ? "▸" : "▾";
          toggle.setAttribute("aria-expanded", String(!detailsRow.hidden));
        });
        body.append(row, detailsRow);
      }
      table.append(body);
      section.append(table);
    }

    if (summary.linked) {
      const connection = el("details", null, { class: "yapp-connection" });
      connection.append(el("summary", "Connection details"));
      connection.append(el("h5", "Item"), detailsList(item));
      if (summary.status) connection.append(el("h5", "Status"), detailsList(summary.status));
      if (summary.institution) {
        connection.append(el("h5", "Institution"), detailsList(institution, ["logo"]));
      }
      section.append(connection);

      const actions = el("p", null, { class: "yapp-actions" });
      const updateButton = el("button", "Update", { type: "button" });
      updateButton.title = "Re-authenticate this connection in Plaid Link";
      updateButton.addEventListener("click", () => update(summary.profile, false));
      const accountsButton = el("button", "Add or remove accounts", { type: "button" });
      accountsButton.addEventListener("click", () => update(summary.profile, true));
      const removeButton = el("button", "Remove", { type: "button" });
      removeButton.title = "Remove this Item from Plaid and delete its token";
      removeButton.addEventListener("click", () => remove(summary.profile));
      actions.append(updateButton, accountsButton, removeButton);
      section.append(actions);
    }
    return section;
  }

  /** @param {string} profile */
  async function refreshItem(profile) {
    const existing = root?.querySelector(`section[data-profile="${CSS.escape(profile)}"]`);
    let section;
    try {
      section = renderItem(check(await ctx.api.get("item", { profile })));
    } catch (e) {
      section = el("section", null, { "data-profile": profile });
      section.append(el("h4", profile));
      section.append(el("p", e instanceof Error ? e.message : String(e), { class: "yapp-error" }));
    }
    if (existing) {
      existing.replaceWith(section);
    } else {
      items.querySelector("p.yapp-empty")?.remove();
      items.append(section);
    }
  }

  async function refreshAll() {
    try {
      const res = check(await ctx.api.get("profiles", {}));
      configError.hidden = !res.config_error;
      configError.textContent = res.config_error
        ? `Plaid is not configured: ${res.config_error}`
        : "";
      environment.hidden = !res.environment;
      environment.textContent = res.environment ?? "";
      environment.title = `Plaid environment: ${res.environment}`;
      environment.classList.toggle("yapp-sandbox", res.environment !== "production");
      items.replaceChildren();
      if (!res.profiles.length) {
        items.append(el("p", "No linked institutions yet.", { class: "yapp-empty" }));
      }
      for (const profile of res.profiles) {
        // Placeholders keep the order while the details load in parallel.
        const section = el("section", null, { "data-profile": profile });
        section.append(el("h4", profile), el("p", "Loading…"));
        items.append(section);
        refreshItem(profile);
      }
    } catch (e) {
      items.replaceChildren();
      fail(e);
    }
  }

  saveForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const profile = /** @type {HTMLInputElement} */ (saveForm.elements.namedItem("profile")).value;
    try {
      const summary = check(await ctx.api.post("exchange", { profile, public_token: publicToken }));
      publicToken = null;
      saveForm.hidden = true;
      say(`Saved ${profile} in the keyring.`);
      items.querySelector("p.yapp-empty")?.remove();
      const existing = root.querySelector(`section[data-profile="${CSS.escape(profile)}"]`);
      const section = renderItem(summary);
      if (existing) existing.replaceWith(section);
      else items.append(section);
    } catch (e) {
      fail(e);
    }
  });
  saveForm.querySelector("[data-yapp-cancel]")?.addEventListener("click", () => {
    publicToken = null;
    saveForm.hidden = true;
    say("Discarded the new link without saving it.");
  });
  for (const button of root.querySelectorAll("[data-yapp-link]")) {
    button.addEventListener("click", () => {
      linkNew([/** @type {HTMLElement} */ (button).dataset.yappLink ?? "transactions"]);
    });
  }

  refreshAll();
}

export default {
  /** @param {any} ctx */
  onExtensionPageLoad(ctx) {
    page(ctx);
  },
};
