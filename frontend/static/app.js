const API_BASE = "/api";

const accountForm = document.getElementById("account-form");
const accountList = document.getElementById("account-list");
const accountStatus = document.getElementById("account-status");
const connectGoogleBtn = document.getElementById("connect-google");
const connectOutlookBtn = document.getElementById("connect-outlook");
const mailList = document.getElementById("mail-list");
const mailTemplate = document.getElementById("mail-item-template");
const searchInput = document.getElementById("search");
const searchButton = document.getElementById("search-btn");
const refreshButton = document.getElementById("refresh-btn");
const searchProvider = document.getElementById("search-provider");

async function fetchJSON(url, options = {}) {
  const response = await fetch(url, {
    headers: {"Content-Type": "application/json"},
    ...options,
  });
  if (!response.ok) {
    const fallback = await response.json().catch(() => ({error: response.statusText}));
    throw new Error(fallback.error || response.statusText);
  }
  return response.json();
}

async function loadAccounts() {
  try {
    const data = await fetchJSON(`${API_BASE}/accounts`);
    accountList.innerHTML = "";
    if (!data.accounts.length) {
      accountList.innerHTML = '<p class="empty">No accounts connected yet.</p>';
      return;
    }
    const list = document.createElement("ul");
    list.classList.add("account-items");
    data.accounts.forEach((account) => {
      const li = document.createElement("li");
      const authLabel = account.auth_type === "oauth" ? "OAuth" : "App Password";
      li.innerHTML = `
        <span class="account-label">${account.label}</span>
        <span class="account-email">${account.email}</span>
        <span class="account-auth">${authLabel}</span>
        <button data-email="${account.email}" class="disconnect">Disconnect</button>
      `;
      list.appendChild(li);
    });
    accountList.appendChild(list);
  } catch (error) {
    accountList.innerHTML = `<p class="error">${error.message}</p>`;
    setAccountStatus(`Failed to load accounts: ${error.message}`, "error");
  }
}

async function loadEmails() {
  try {
    const data = await fetchJSON(`${API_BASE}/emails`);
    renderEmails(data.emails);
    searchProvider.textContent = "";
  } catch (error) {
    mailList.innerHTML = `<li class="error">${error.message}</li>`;
  }
}

function renderEmails(emails) {
  mailList.innerHTML = "";
  if (!emails.length) {
    mailList.innerHTML = '<li class="empty">No emails to show.</li>';
    return;
  }
  emails.forEach((email) => {
    const clone = mailTemplate.content.cloneNode(true);
    clone.querySelector(".mail-subject").textContent = email.subject || "(No Subject)";
    clone.querySelector(".mail-from").textContent = email.sender || "Unknown";
    clone.querySelector(".mail-account").textContent = `${email.provider.toUpperCase()} • ${email.account_email}`;
    clone.querySelector(".mail-timestamp").textContent = email.timestamp ? new Date(email.timestamp).toLocaleString() : "";
    clone.querySelector(".mail-snippet").textContent = email.snippet || "";
    mailList.appendChild(clone);
  });
}

accountForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const provider = document.getElementById("provider").value;
  const email = document.getElementById("email").value.trim();
  const password = document.getElementById("password").value;
  const label = document.getElementById("label").value.trim();

  try {
    await fetchJSON(`${API_BASE}/accounts`, {
      method: "POST",
      body: JSON.stringify({provider, email, password, label}),
    });
    accountForm.reset();
    setAccountStatus(`Connected ${email} successfully.`, "success");
    await loadAccounts();
    await loadEmails();
  } catch (error) {
    setAccountStatus(error.message, "error");
  }
});

accountList.addEventListener("click", async (event) => {
  if (!event.target.matches(".disconnect")) return;
  const email = event.target.dataset.email;
  try {
    await fetchJSON(`${API_BASE}/accounts/${encodeURIComponent(email)}`, {
      method: "DELETE",
    });
    setAccountStatus(`Disconnected ${email}.`, "success");
    await loadAccounts();
    await loadEmails();
  } catch (error) {
    setAccountStatus(error.message, "error");
  }
});

searchButton.addEventListener("click", () => performSearch());
searchInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    performSearch();
  }
});

refreshButton.addEventListener("click", loadEmails);

async function performSearch() {
  const query = searchInput.value.trim();
  if (!query) {
    loadEmails();
    return;
  }
  try {
    const data = await fetchJSON(`${API_BASE}/search?q=${encodeURIComponent(query)}`);
    renderEmails(data.emails);
    searchProvider.textContent = `Search provider: ${data.provider}`;
  } catch (error) {
    searchProvider.textContent = "Search error";
    setAccountStatus(error.message, "error");
  }
}

async function startOAuth(provider) {
  try {
    const data = await fetchJSON(`${API_BASE}/oauth/${provider}/start`);
    if (data.auth_url) {
      window.location.href = data.auth_url;
    } else {
      setAccountStatus("Failed to start OAuth flow.", "error");
    }
  } catch (error) {
    setAccountStatus(error.message, "error");
  }
}

function setAccountStatus(message, type = "") {
  if (!accountStatus) return;
  accountStatus.textContent = message || "";
  accountStatus.classList.remove("success", "error");
  if (type) {
    accountStatus.classList.add(type);
  }
}

function initFromQueryParams() {
  const params = new URLSearchParams(window.location.search);
  const status = params.get("oauth_status");
  if (status) {
    const message = params.get("message") || "";
    const type = status === "success" ? "success" : "error";
    setAccountStatus(message, type);
    window.history.replaceState({}, document.title, window.location.pathname);
  }
}

if (connectGoogleBtn) {
  connectGoogleBtn.addEventListener("click", () => startOAuth("google"));
}
if (connectOutlookBtn) {
  connectOutlookBtn.addEventListener("click", () => startOAuth("outlook"));
}

initFromQueryParams();
loadAccounts();
loadEmails();
