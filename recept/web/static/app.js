// While a step runs, poll its state and reload the page when it is done.
const job = document.querySelector("[data-job]");
if (job) {
  const tick = async () => {
    try {
      const state = await (await fetch(job.dataset.job)).json();
      if (!state.running) { location.reload(); return; }
    } catch (error) { /* server restarting: try again */ }
    setTimeout(tick, 1500);
  };
  setTimeout(tick, 1500);
}
// Buttons that start Claude or overwrite work ask first.
document.querySelectorAll("form[data-confirm]").forEach((form) =>
  form.addEventListener("submit", (event) => { if (!confirm(form.dataset.confirm)) event.preventDefault(); }));

// Typed text is never lost: a changed form marked data-keep (the brief, a post) is saved first
// whenever another form on the page is sent. "Spremi sve" also sends chosen files not yet added.
const kept = [...document.querySelectorAll("form[data-keep]")];
kept.forEach((form) => form.addEventListener("input", () => { form.dataset.dirty = "1"; }));
const send = async (form) => {
  // getAttribute: a button named "action" (the brief's) would hide form.action
  const response = await fetch(form.getAttribute("action"), { method: "POST", body: new FormData(form) });
  const error = new URL(response.url).searchParams.get("err");
  if (error) throw new Error(error);
};
const resend = (form, submitter) => {
  if (submitter && submitter.name) {
    form.append(Object.assign(document.createElement("input"), { type: "hidden", name: submitter.name, value: submitter.value }));
  }
  HTMLFormElement.prototype.submit.call(form);  // no second submit event, so no second confirm
};
// One submission at a time: a second click while the page is still saving (a reel takes seconds)
// would do the same work twice. A download keeps the page open, so the guard also lifts after a while.
let sending = null;
const done = () => { clearTimeout(sending); sending = null; document.body.classList.remove("busy"); };
window.addEventListener("pageshow", done);
document.querySelectorAll("form").forEach((form) => form.addEventListener("submit", async (event) => {
  if (event.defaultPrevented) return;  // cancelled in a confirm dialog
  if (sending) { event.preventDefault(); return; }
  sending = setTimeout(done, 20000);
  document.body.classList.add("busy");
  const pending = kept.filter((other) => other !== form && other.dataset.dirty);
  const uploads = event.submitter && "all" in event.submitter.dataset
    ? [...document.querySelectorAll("form[data-upload]")].filter((f) => [...f.querySelectorAll("input[type=file]")].some((i) => i.files.length))
    : [];
  if (!pending.length && !uploads.length) return;
  event.preventDefault();
  try {
    for (const other of [...pending, ...uploads]) { await send(other); delete other.dataset.dirty; }
  } catch (error) { done(); alert(error.message); return; }
  resend(form, event.submitter);
}));

// Filter a long list (the store's products) as you type; letters with or without accents match.
const plain = (text) => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
document.querySelectorAll("[data-filter]").forEach((box) => box.addEventListener("input", () => {
  const query = plain(box.value.trim());
  document.querySelectorAll(`#${box.dataset.filter} label`).forEach((label) => {
    label.style.display = plain(label.textContent).includes(query) ? "" : "none";
  });
}));

// Slide photos are shown, not only named: the chosen one as a preview, and any one can be picked by its picture.
document.querySelectorAll("[data-picker]").forEach((box) => {
  const select = box.querySelector("select"), preview = box.querySelector("img.preview");
  const thumbs = [...box.querySelectorAll("[data-pick]")];
  const show = () => {
    preview.hidden = !select.value;
    if (select.value) preview.src = box.dataset.picker + select.value;
    thumbs.forEach((thumb) => thumb.classList.toggle("on", thumb.dataset.pick === select.value));
  };
  select.addEventListener("change", show);
  thumbs.forEach((thumb) => thumb.addEventListener("click", () => {
    select.value = thumb.dataset.pick;
    show();
    select.dispatchEvent(new Event("input", { bubbles: true }));  // marks the post as changed, so it is kept
  }));
});
