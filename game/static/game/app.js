/* От ларька до сети — небольшой JS поверх HTMX.
   Логики учёта здесь нет: только подсказки в формах и анимации. */
(function () {
  "use strict";

  const NBSP = " ";

  function fmtMoney(kop) {
    const neg = kop < 0;
    kop = Math.abs(Math.round(kop));
    const rub = Math.floor(kop / 100);
    const rest = kop % 100;
    let text = String(rub).replace(/\B(?=(\d{3})+(?!\d))/g, NBSP);
    if (rest) text += "," + String(rest).padStart(2, "0");
    return (neg ? "−" : "") + text + NBSP + "₽";
  }
  window.fmtMoney = fmtMoney;

  // --- Вкладки панели действий -------------------------------------------
  function activateTab(root, name) {
    root.querySelectorAll("[data-tab]").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
    root.querySelectorAll("[data-panel]").forEach((p) => p.classList.toggle("active", p.dataset.panel === name));
  }

  function initPanels(root) {
    const panels = root;
    const saved = sessionStorage.getItem("panel-tab");
    if (saved && panels.querySelector(`[data-tab="${saved}"]`)) activateTab(panels, saved);
    panels.querySelectorAll("[data-tab]").forEach((btn) =>
      btn.addEventListener("click", () => {
        activateTab(panels, btn.dataset.tab);
        sessionStorage.setItem("panel-tab", btn.dataset.tab);
      })
    );
    panels.querySelectorAll("[data-buy-form]").forEach(initBuyForm);
    panels.querySelectorAll("[data-sell-form]").forEach(initSellForm);
  }

  // --- Закупка: цены выбранного поставщика и итог -------------------------
  function initBuyForm(form) {
    const free = parseInt(form.dataset.cash || "0", 10);
    const total = form.querySelector("[data-total]");
    const after = form.querySelector("[data-after]");
    const hint = form.querySelector("[data-hint]");

    function recalc() {
      const sup = form.querySelector("input[name=supplier]:checked");
      if (!sup) return;
      const minBatch = parseInt(sup.dataset.min || "1", 10);
      let sum = 0;
      let tooSmall = [];
      form.querySelectorAll("tr[data-costs]").forEach((row) => {
        const costs = JSON.parse(row.dataset.costs);
        const cost = costs[sup.value];
        row.querySelector("[data-cost]").textContent = fmtMoney(cost);
        const input = row.querySelector("input.qty");
        const qty = parseInt(input.value || "0", 10) || 0;
        if (qty > 0 && qty < minBatch) tooSmall.push(row.cells[0].textContent.trim());
        sum += qty * cost;
      });
      total.textContent = fmtMoney(sum);
      after.textContent = fmtMoney(free - sum);
      after.classList.toggle("is-bad", free - sum < 0);
      const notes = [];
      if (free - sum < 0) notes.push("Не хватает " + fmtMoney(sum - free) + " — заказ не пройдёт.");
      if (tooSmall.length) notes.push("Минимальная партия у этого поставщика — " + minBatch + " шт.");
      if (parseInt(sup.dataset.lead, 10) > 0) notes.push("Товар приедет через " + sup.dataset.lead + " дн.; оплата при получении, до тех пор деньги отложены.");
      hint.textContent = notes.join(" ");
    }
    form.addEventListener("input", recalc);
    form.addEventListener("change", recalc);
    recalc();
  }

  function initSellForm(form) {
    const total = form.querySelector("[data-total]");
    function recalc() {
      let sum = 0;
      form.querySelectorAll("tr[data-price]").forEach((row) => {
        const qty = parseInt(row.querySelector("input.qty").value || "0", 10) || 0;
        sum += qty * parseInt(row.dataset.price, 10);
      });
      total.textContent = fmtMoney(sum);
    }
    form.addEventListener("input", recalc);
    recalc();
  }

  // --- Тосты --------------------------------------------------------------
  function toast(text, kind) {
    const box = document.getElementById("toasts");
    if (!box) return;
    const el = document.createElement("div");
    el.className = "toast" + (kind ? " toast--" + kind : "");
    el.textContent = text;
    box.appendChild(el);
    setTimeout(() => el.remove(), 6000);
  }
  window.gameToast = toast;

  // --- Журнал: «подробно» открывает и закрывает строку ---------------------
  document.addEventListener("htmx:beforeRequest", (e) => {
    const el = e.detail.elt;
    if (el && el.dataset && el.dataset.toggleDetail) {
      const target = document.getElementById(el.dataset.toggleDetail);
      if (target && target.innerHTML.trim()) {
        target.innerHTML = "";
        e.preventDefault();
      }
    }
  });

  // --- Форма правила: показываем поля только нужного режима ---------------
  function initRuleForm(form) {
    const mode = form.querySelector("select[name=mode]");
    if (!mode) return;
    const hint = form.querySelector("[data-mode-hint]");
    function apply() {
      const fixed = mode.value === "fixed";
      form.querySelectorAll(".field-threshold, .field-target").forEach((el) => el.classList.toggle("hidden", !fixed));
      form.querySelectorAll(".field-safety_days, .field-cover_days").forEach((el) => el.classList.toggle("hidden", fixed));
      hint.textContent = fixed
        ? "Фиксированный порог: когда остаток вместе с товаром в пути опустится до порога, правило закажет товар до уровня «заказать до»."
        : "По прогнозу: порог = прогноз спроса × (срок поставки + страховые дни), заказ — до прогноза × (срок поставки + дни покрытия). Прогноз берётся из адаптации и меняется вместе с продажами.";
    }
    mode.addEventListener("change", apply);
    apply();
  }
  document.addEventListener("DOMContentLoaded", () => document.querySelectorAll(".rule-form").forEach(initRuleForm));

  // --- Анимация дня: повтор реальных визитов покупателей ---------------------
  function playDay(modal) {
    let data = null;
    try { data = JSON.parse(modal.dataset.replay || "null"); } catch (e) { data = null; }
    const street = document.getElementById("street");
    const scene = document.getElementById("scene");
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let finished = false;
    const timers = [];
    function finish() {
      if (finished) return;
      finished = true;
      timers.forEach(clearTimeout);
      if (street) street.innerHTML = "";
      document.querySelectorAll(".skip-day").forEach((b) => b.remove());
      modal.classList.remove("is-hidden");
      htmx.trigger(document.body, "state-changed");
    }
    if (!data || !street || !scene || reduce || !data.visits.length || String(data.store) !== scene.dataset.store) {
      finish();
      return;
    }
    modal.classList.add("is-hidden");
    const skip = document.createElement("button");
    skip.className = "btn skip-day";
    skip.textContent = `Пропустить ⏭  (${data.total} покупателей)`;
    skip.addEventListener("click", finish);
    scene.appendChild(skip);

    const register = scene.querySelector("[data-cash]");
    const exact = data.shown === data.total; // все визиты показаны — можно менять остатки на полках
    const gap = Math.max(140, Math.min(420, 9000 / data.visits.length));
    const later = (fn, ms) => timers.push(setTimeout(fn, ms));

    function slot(pid) { return scene.querySelector(`.slot[data-product="${pid}"]`); }
    function flash(el, cls) { if (!el) return; el.classList.remove(cls); void el.offsetWidth; el.classList.add(cls); }

    function spawn(v, idx) {
      const el = document.createElement("div");
      el.className = "customer";
      el.title = v.who;
      el.textContent = v.persona;
      street.appendChild(el);
      const stop = 34 + (idx % 5) * 6; // немного разные места у прилавка
      void el.offsetWidth; // зафиксировать стартовую позицию, чтобы сработал переход
      el.style.left = stop + "%";
      later(() => {
        const bubble = document.createElement("span");
        const bad = v.wishes.filter((w) => w.o === "nostock").length;
        const dear = v.wishes.filter((w) => w.o === "dear").length;
        bubble.className = "bubble" + (v.spent ? "" : bad ? " no" : dear ? " dear" : "");
        bubble.textContent = v.wishes.map((w) => w.emoji + (w.o === "nostock" ? "❌" : w.o === "dear" ? "💸" : w.o === "partial" ? "½" : "✓")).join(" ");
        el.appendChild(bubble);
        v.wishes.forEach((w) => {
          const s = slot(w.pid);
          if (w.o === "bought" || w.o === "partial") {
            flash(s, "pulse");
            if (exact && s) {
              const q = s.querySelector("[data-qty]");
              if (q) q.textContent = Math.max(0, parseInt(q.textContent, 10) - w.b);
            }
          } else if (w.o === "nostock") {
            flash(s, "sad");
          }
        });
        if (v.spent && register) {
          if (v.cash_after !== null) register.textContent = fmtMoney(v.cash_after);
          flash(register.parentElement, "bump");
          const coin = document.createElement("div");
          coin.className = "coin";
          coin.textContent = "+" + fmtMoney(v.spent);
          const r = register.getBoundingClientRect();
          const sr = scene.getBoundingClientRect();
          coin.style.left = (r.left - sr.left) + "px";
          coin.style.top = (r.top - sr.top - 10) + "px";
          scene.appendChild(coin);
          later(() => coin.remove(), 1200);
        }
        later(() => {
          el.style.left = "108%";
          el.style.opacity = "0";
          later(() => el.remove(), 1200);
        }, 750);
      }, 1100);
    }
    data.visits.forEach((v, i) => later(() => spawn(v, i), i * gap));
    later(finish, data.visits.length * gap + 2200);
  }

  document.addEventListener("htmx:afterSwap", (e) => {
    const target = e.detail.target;
    if (target && target.id === "day-report") {
      const modal = target.querySelector(".modal[data-replay]");
      if (modal) playDay(modal);
    }
  });

  // --- Модальные окна -------------------------------------------------------
  document.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-close-modal]");
    if (btn) btn.closest(".modal").remove();
    else if (e.target.classList && e.target.classList.contains("modal") && !e.target.querySelector("[hx-trigger^=load]")) e.target.remove();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") document.querySelectorAll(".modal").forEach((m) => { if (!m.querySelector("[hx-trigger^=load]")) m.remove(); });
  });

  // htmx.onLoad срабатывает и при загрузке страницы, и для каждого нового фрагмента.
  htmx.onLoad((el) => {
    const panels = el.id === "panels" ? el : el.querySelector && el.querySelector("#panels");
    if (panels && !panels.dataset.ready) {
      panels.dataset.ready = "1";
      initPanels(panels);
    }
  });
  document.addEventListener("DOMContentLoaded", () => {
    document.body.addEventListener("toast", (e) => {
      const items = Array.isArray(e.detail.value) ? e.detail.value : [e.detail];
      items.forEach((t) => toast(t.text, t.kind));
    });
  });
})();
