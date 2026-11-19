/* JS mínimo do legado: auto-submit dos selects dependentes e modal de confirmação.
   Tudo funciona sem JS (botão "Atualizar opções" e página de confirmação). */
(function () {
  document.documentElement.className += " com-js";
  document.querySelectorAll("[data-autosubmit]").forEach(function (sel) {
    sel.addEventListener("change", function () {
      var form = sel.form, acao = form.querySelector("button[data-recarregar]");
      if (acao) { acao.click(); } else { form.submit(); }
    });
  });
  document.querySelectorAll("form[data-confirmar]").forEach(function (form) {
    var dialog = document.getElementById(form.getAttribute("data-confirmar"));
    if (!dialog || typeof dialog.showModal !== "function") return;
    form.addEventListener("submit", function (ev) {
      if (ev.submitter && ev.submitter.hasAttribute("data-recarregar")) return;
      var conf = form.querySelector("input[name=confirmado]");
      if (conf && conf.value === "True") return;
      ev.preventDefault();
      dialog.showModal();
      var ok = dialog.querySelector("[data-ok]");
      if (ok) ok.focus();
    });
    dialog.querySelector("[data-ok]").addEventListener("click", function () {
      var conf = form.querySelector("input[name=confirmado]");
      conf.value = "True"; dialog.close(); form.submit();
    });
    dialog.querySelector("[data-cancelar]").addEventListener("click", function () { dialog.close(); });
  });
})();
