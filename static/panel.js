const switcher = document.querySelector(".switch");
document.addEventListener("click", event => {
  if (switcher && !switcher.contains(event.target)) switcher.open = false;
});
document.addEventListener("keydown", event => {
  if (switcher && event.key === "Escape") switcher.open = false;
});
document.querySelector("[data-add]")?.addEventListener("click", () => {
  switcher.open = false;
  document.querySelector("dialog").showModal();
});

for (const button of document.querySelectorAll("[data-copy]")) {
  const target = document.getElementById(button.dataset.copy);
  const label = button.textContent;
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(target.textContent);
      button.textContent = "Copied";
    } catch {
      window.getSelection().selectAllChildren(target);
      button.textContent = "Copy manually";
    }
    setTimeout(() => { button.textContent = label; }, 2500);
  });
}

for (const chart of document.querySelectorAll(".trend")) {
  const bars = [...chart.children];
  const peak = Math.max(1, ...bars.map(bar => Number(bar.dataset.events)));
  for (const bar of bars) {
    bar.style.height = Math.max(2, 28 * bar.dataset.events / peak) + "px";
  }
}

const statusText = document.querySelector("[data-check]");
if (statusText) {
  const check = async () => {
    try {
      const result = await fetch(location.href, {cache: "no-store"});
      if (!result.ok || result.redirected) throw Error();
      const page = new DOMParser().parseFromString(await result.text(), "text/html");
      if (page.querySelector(".setup .ok")) location.reload();
      else setTimeout(check, 5000);
    } catch {
      statusText.textContent = "Unable to check delivery. Refresh to try again.";
    }
  };
  setTimeout(check, 5000);
}

const filters = document.querySelector(".filter-toggle");
if (filters) {
  const panel = document.getElementById("filters");
  const phone = window.matchMedia("(max-width: 740px)");
  const setOpen = open => {
    panel.classList.toggle("collapsed", !open);
    filters.setAttribute("aria-expanded", String(open));
  };
  filters.hidden = false;
  filters.addEventListener("click", () => setOpen(panel.classList.contains("collapsed")));
  phone.addEventListener("change", () => setOpen(!phone.matches));
  setOpen(!phone.matches);
}
