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
