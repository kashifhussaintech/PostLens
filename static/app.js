// Python has already checked the posts, extracted contacts and matched keywords.
const [posts, fields, defaultName, defaultSkills] = JSON.parse(document.querySelector("#data").textContent);
const filters = document.querySelector("#filters");
const profile = document.querySelector("#profile");
const editor = document.querySelector("#editor");
const table = document.querySelector("table");
const savedTab = document.querySelector("#saved");
const allTab = document.querySelector("#all");
const empty = document.querySelector(".empty");
const order = document.querySelector("#order");
const download = document.querySelector("#csv");
const saved = new Set();
const now = Date.now();
let savedOnly = false;
let matches = [];
let csvURL = "";
let team = "";
let myName = defaultName;
let mySkills = defaultSkills;

// Replace the two profile fields in the original draft only.
function original(post) {
  if (team) {
    const names = {recruiter_name:post.author_name, role:post.job_title,
      company:post.company, my_name:myName, my_skills:mySkills};
    // Leave unrecognized placeholders alone so mistakes stay visible.
    return team.replace(/\{(recruiter_name|role|company|my_name|my_skills)\}/g, (_, key) => names[key]);
  }
  return post.draft.replace("I work with " + defaultSkills, () => "I work with " + mySkills)
    .slice(0, -defaultName.length) + myName;
}

// Count words and keep an empty draft off the clipboard.
function describeDraft(post) {
  const text = post.box.value.trim();
  const count = text ? text.split(/\s+/).length : 0;
  post.row.querySelector(".words").textContent = count + (count === 1 ? " word" : " words") +
    (post.edited ? " · Edited" : "");
  post.row.querySelector(".copy").disabled = !text;
}

// Copy exactly what the user sees, or select it for manual copying.
async function copyDraft(post) {
  const label = post.row.querySelector(".copy span");
  try {
    await navigator.clipboard.writeText(post.box.value);
    label.textContent = "Copied!";
  } catch {
    post.box.select();
    label.textContent = "Selected · Copy manually";
  }
  // Reset the confirmation for the next copy.
  setTimeout(() => {label.textContent = "Copy draft";}, 2300);
}

// Show the local API response or its offline equivalent alongside the post.
async function inspectContact(post, panel) {
  if (!panel.open) return;
  const path = "/api/posts/" + post.id;
  const source = panel.querySelector("small");
  const output = panel.querySelector("pre");
  const embedded = location.protocol === "file:";
  let contact = {};
  if (embedded) {
    source.textContent = "Offline copy · no request";
    for (const key of ["id","author_name","location","email","phone","job_title","company"]) {
      contact[key] = post[key];
    }
  } else {
    source.textContent = "GET " + path;
    try {
      const response = await fetch(path);
      if (!response.ok) throw new Error("Contact unavailable");
      contact = await response.json();
    } catch {
      output.textContent = "Check that the local server is running, then reopen this panel.";
      return;
    }
  }
  output.textContent = JSON.stringify(contact,null,2);
}

// Add the interactions for one table entry.
function connect(post) {
  post.row = document.querySelector('tbody[data-id="' + post.id + '"]');
  post.box = post.row.querySelector(".draft");
  const toggle = post.row.querySelector(".toggle");
  const review = post.row.querySelector(".review").closest("tr");
  const star = post.row.querySelector(".save");
  const panel = post.row.querySelector(".inspect");
  // Fetch details only when the reader opens the panel.
  panel.ontoggle = () => inspectContact(post, panel);
  post.posted_at = new Date(now - post.minutes * 60000).toISOString();
  post.row.querySelector("time").dateTime = post.posted_at;
  // Show the original and editable reply together.
  toggle.onclick = () => {
    review.hidden = !review.hidden;
    toggle.setAttribute("aria-expanded", String(!review.hidden));
    if (!review.hidden) review.scrollIntoView({block:"nearest"});
  };
  // Save the post for this browser tab only.
  star.onclick = () => {
    if (saved.has(post.id)) saved.delete(post.id);
    else saved.add(post.id);
    star.setAttribute("aria-pressed", String(saved.has(post.id)));
    star.setAttribute("aria-label", (saved.has(post.id) ? "Unsave " : "Save ") + post.job_title + " at " + post.company);
    refresh();
  };
  // Remember edits even when a filter hides this row.
  post.box.oninput = () => {
    post.edited = post.box.value !== original(post);
    describeDraft(post);
  };
  // Ask before discarding an edited draft.
  post.row.querySelector(".restore").onclick = () => {
    if (post.edited && !confirm("Replace your edits with the original draft?")) return;
    post.box.value = original(post);
    post.edited = false;
    describeDraft(post);
  };
  // Copy the draft for this row only.
  post.row.querySelector(".copy").onclick = () => copyDraft(post);
  describeDraft(post);
}

// Sort the posts by age or by the company name.
function comparePosts(a,b) {
  if (order.selectedIndex === 2) return a.company.localeCompare(b.company);
  return order.selectedIndex === 1 ? b.minutes - a.minutes : a.minutes - b.minutes;
}

// Apply the controls immediately. Keep all draft edits in their original rows.
function refresh() {
  const data = new FormData(filters);
  const keywords = data.getAll("keyword");
  const country = data.get("country").toUpperCase();
  const query = document.querySelector("#query").value.trim().toLowerCase();
  const valid = filters.elements.hours.validity.valid;
  let count = 0;
  let kept = 0;
  matches = [];
  for (const post of posts) {
    const labels = [];
    for (const tag of post.row.querySelectorAll(".tags span")) {
      tag.hidden = !keywords.includes(tag.textContent);
      if (!tag.hidden) labels.push(tag.textContent);
    }
    const text = [post.post_text,post.location,post.author_name].join(" ").toLowerCase();
    const match = valid && labels.length && post.minutes <= Number(data.get("hours")) * 60 &&
      (country === "ALL" || post.country === country) &&
      (!data.has("c2c") || post.contract) && text.includes(query);
    if (match) count++;
    if (match && saved.has(post.id)) kept++;
    post.row.hidden = !match || (savedOnly && !saved.has(post.id));
    if (!post.row.hidden) matches.push({...post,matched_keywords:labels.join(", ")});
  }
  allTab.querySelector("b").textContent = count;
  savedTab.querySelector("b").textContent = kept;
  allTab.setAttribute("aria-pressed",String(!savedOnly));
  savedTab.setAttribute("aria-pressed",String(savedOnly));
  table.parentElement.hidden = !matches.length;
  download.hidden = !matches.length;
  empty.hidden = Boolean(matches.length);
  let hint = "Try another search or widen the time window.";
  if (savedOnly) hint = "Star a result in Matches, or widen your filters to see saved posts.";
  if (!keywords.length) hint = "Choose at least one keyword.";
  if (!valid) hint = "Choose a whole number of hours between 1 and 168.";
  empty.querySelector("p").textContent = hint;
}

// Protect spreadsheet cells and quote any embedded punctuation.
function quoteCSV(value) {
  let text = String(value);
  if (/^[=+@-]/.test(text.trimStart())) text = "'" + text;
  return '"' + text.replaceAll('"','""') + '"';
}

// Export the current view in its on-screen order without personal draft text.
function prepareCSV() {
  const lines = [fields.join(",")];
  for (const row of matches) {
    const cells = [];
    for (const key of fields) cells.push(quoteCSV(row[key]));
    lines.push(cells.join(","));
  }
  if (csvURL) URL.revokeObjectURL(csvURL);
  csvURL = URL.createObjectURL(new Blob([lines.join("\r\n")],{type:"text/csv;charset=utf-8"}));
  download.href = csvURL;
}

// Move whole table sections so the drafts stay attached when the order changes.
function sortRows() {
  posts.sort(comparePosts);
  for (const post of posts) table.append(post.row);
  refresh();
}

// Restore the default search without deleting any saved work.
function reset() {
  filters.reset();
  filters.elements.hours.value = 24;
  filters.elements.country.value = "US";
  filters.elements.c2c.checked = false;
  for (const chip of filters.querySelectorAll('[name="keyword"]')) chip.checked = true;
  order.selectedIndex = 0;
  savedOnly = false;
  sortRows();
}

// Apply the new profile only to drafts the user hasn't edited.
function updateProfile(event) {
  event.preventDefault();
  team = editor.elements.team.value.trim();
  myName = editor.elements.your_name.value.trim();
  mySkills = editor.elements.your_skills.value.trim();
  for (const post of posts) {
    if (!post.edited) post.box.value = original(post);
    describeDraft(post);
  }
  profile.close();
}

// Restore the last confirmed profile when opening the editor.
function showProfile() {
  editor.elements.team.value = team;
  editor.elements.your_name.value = myName;
  editor.elements.your_skills.value = mySkills;
  profile.showModal();
}

for (const post of posts) connect(post);
filters.oninput = refresh;
// Pressing Enter should keep the current review open.
filters.onsubmit = event => event.preventDefault();
order.onchange = sortRows;
download.onclick = prepareCSV;
document.querySelector("#clearFilters").onclick = reset;
empty.querySelector("button").onclick = reset;
// Switch between the two filtered lists.
allTab.onclick = () => {savedOnly = false; refresh();};
savedTab.onclick = () => {savedOnly = true; refresh();};
document.querySelector("#profile-button").onclick = showProfile;
// Cancel changes without saving.
document.querySelector("#cancel").onclick = () => profile.close();
editor.onsubmit = updateProfile;
refresh();
