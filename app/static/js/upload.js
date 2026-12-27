/* Photo uploads: instant previews, checks before sending and a progress bar.
 * Progressive enhancement: without this script the forms still post normally and the server checks everything. */
(function () {
  "use strict";

  function mb(bytes) {
    if (bytes < 1048576) return Math.max(1, Math.round(bytes / 1024)) + " KB";
    return (bytes / 1048576).toFixed(1).replace(".", ",") + " MB";
  }

  function init(root) {
    var cfg = JSON.parse(root.getAttribute("data-upload-config"));
    var input = root.querySelector("input[type=file]");
    var errorBox = root.querySelector(".upload-error");
    var list = root.querySelector(".upload-previews");
    var multiple = input.multiple;
    var files = [];
    var urls = [];

    function key(f) { return f.name + "|" + f.size + "|" + f.lastModified; }

    function dimensions(file) {
      return new Promise(function (resolve) {
        var url = URL.createObjectURL(file);
        var img = new Image();
        img.onload = function () { URL.revokeObjectURL(url); resolve({ w: img.naturalWidth, h: img.naturalHeight }); };
        img.onerror = function () { URL.revokeObjectURL(url); resolve(null); };
        img.src = url;
      });
    }

    async function check(file) {
      if (cfg.types.indexOf(file.type) === -1) return { error: "no es JPG, PNG ni WebP." };
      if (file.size > cfg.maxBytes) {
        return { error: "pesa " + mb(file.size) + " y el máximo es " + mb(cfg.maxBytes) + ". Prueba reducirla o guardarla como JPG." };
      }
      var d = await dimensions(file);
      if (!d) return { error: "no se pudo leer como imagen. Prueba con otra." };
      var limit = file.type === "image/jpeg" ? cfg.maxPixelsJpeg : cfg.maxPixelsOther;
      if (d.w * d.h > limit) {
        return { error: "tiene " + d.w + " × " + d.h + " px, es demasiado grande. Redúcela y vuelve a subirla." };
      }
      return { warn: d.w < cfg.minWidth ? "Es pequeña (" + d.w + " px de ancho) y puede verse borrosa." : "" };
    }

    function sync() {
      var dt = new DataTransfer();
      files.forEach(function (item) { dt.items.add(item.file); });
      input.files = dt.files;
      render();
    }

    function render() {
      urls.forEach(URL.revokeObjectURL);
      urls = [];
      list.textContent = "";
      files.forEach(function (item, index) {
        var url = URL.createObjectURL(item.file);
        urls.push(url);
        var tile = document.createElement("div");
        tile.className = "upload-tile";
        var img = document.createElement("img");
        img.src = url;
        img.alt = "Vista previa de " + item.file.name;
        tile.appendChild(img);
        var info = document.createElement("div");
        info.className = "upload-tile-info";
        var name = document.createElement("p");
        name.className = "upload-tile-name";
        name.textContent = item.file.name + " · " + mb(item.file.size);
        info.appendChild(name);
        var status = document.createElement("p");
        status.className = "upload-tile-status";
        status.textContent = item.warn || "Lista para subir";
        info.appendChild(status);
        if (multiple && index === 0) {
          var badge = document.createElement("span");
          badge.className = "photo-badge";
          badge.textContent = "Principal";
          info.appendChild(badge);
        }
        var actions = document.createElement("div");
        actions.className = "upload-tile-actions";
        if (multiple && index > 0) {
          actions.appendChild(button("Hacer principal", function () {
            files.unshift(files.splice(index, 1)[0]);
            sync();
          }));
        }
        actions.appendChild(button("Quitar", function () {
          files.splice(index, 1);
          sync();
        }));
        info.appendChild(actions);
        tile.appendChild(info);
        list.appendChild(tile);
      });
    }

    function button(label, onclick) {
      var b = document.createElement("button");
      b.type = "button";
      b.className = "btn-secondary";
      b.textContent = label;
      b.addEventListener("click", onclick);
      return b;
    }

    function showErrors(messages) {
      errorBox.textContent = "";
      errorBox.hidden = messages.length === 0;
      messages.forEach(function (text) {
        var p = document.createElement("p");
        p.textContent = text;
        errorBox.appendChild(p);
      });
      if (messages.length) { errorBox.tabIndex = -1; errorBox.focus(); }
    }

    input.addEventListener("change", async function () {
      var chosen = Array.prototype.slice.call(input.files);
      var messages = [];
      if (!multiple) files = [];
      for (var i = 0; i < chosen.length; i++) {
        var file = chosen[i];
        if (files.some(function (x) { return key(x.file) === key(file); })) continue;
        if (files.length >= cfg.maxFiles) {
          messages.push("«" + file.name + "» no se agregó: el máximo es " + cfg.maxFiles + " fotos.");
          continue;
        }
        var result = await check(file);
        if (result.error) messages.push("«" + file.name + "» " + result.error);
        else files.push({ file: file, warn: result.warn });
      }
      showErrors(messages);
      sync();
    });
  }

  function enhanceForm(form) {
    if (!window.XMLHttpRequest || !window.FormData) return;
    var bar = document.createElement("div");
    bar.className = "upload-progress";
    bar.hidden = true;
    bar.innerHTML = '<progress max="100" value="0" aria-label="Progreso de la subida"></progress><span class="upload-progress-text" role="status"></span><button type="button" class="btn-secondary">Cancelar</button>';
    form.appendChild(bar);
    var progress = bar.querySelector("progress");
    var text = bar.querySelector("span");
    var cancel = bar.querySelector("button");
    var submit = form.querySelector("[type=submit]");

    form.addEventListener("submit", function (event) {
      var hasFiles = Array.prototype.some.call(form.querySelectorAll("input[type=file]"), function (i) { return i.files.length; });
      if (!hasFiles) return;
      event.preventDefault();
      var xhr = new XMLHttpRequest();
      xhr.open("POST", form.action);
      bar.hidden = false;
      submit.disabled = true;
      text.textContent = "Subiendo…";
      xhr.upload.onprogress = function (e) {
        if (!e.lengthComputable) return;
        var pct = Math.round((e.loaded / e.total) * 100);
        progress.value = pct;
        text.textContent = pct < 100 ? "Subiendo… " + pct + " %" : "Procesando las fotos…";
      };
      xhr.onload = function () {
        if (xhr.status < 400 && xhr.responseURL && xhr.responseURL !== form.action) {
          window.location.href = xhr.responseURL;
          return;
        }
        document.open();
        document.write(xhr.responseText);
        document.close();
      };
      xhr.onerror = function () {
        bar.hidden = true;
        submit.disabled = false;
        window.alert("No se pudo enviar. Revisa tu conexión e inténtalo de nuevo.");
      };
      cancel.onclick = function () {
        xhr.abort();
        bar.hidden = true;
        submit.disabled = false;
      };
      xhr.send(new FormData(form));
    });
  }

  function counters() {
    document.querySelectorAll("textarea[data-counter]").forEach(function (area) {
      var out = document.querySelector('[data-counter-for="' + area.id + '"]');
      if (!out) return;
      var max = area.getAttribute("data-counter");
      var update = function () { out.textContent = area.value.length + " de " + max + " caracteres"; };
      area.addEventListener("input", update);
      update();
    });
  }

  // A logo that fails to load leaves the initials behind it visible
  document.addEventListener("error", function (event) {
    var el = event.target;
    if (el && el.tagName === "IMG" && el.hasAttribute("data-hide-on-error")) el.hidden = true;
  }, true);

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-upload]").forEach(init);
    document.querySelectorAll("form[data-upload-form]").forEach(enhanceForm);
    counters();
  });
})();
