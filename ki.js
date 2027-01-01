const VANLIGE = [
  ["Kundebehandler", "kundebehandler"],
  ["Regnskapsfører", "regnskapsfører"],
  ["Programmerer", "programmerer"],
  ["Sykepleier", "sykepleier"],
  ["Lærer", "lærer"],
  ["Frisør", "frisør"]
];

const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
}[c]));
const httpsUrl = (u) => {
  const s = String(u ?? "").trim();
  if (!/^https:\/\//i.test(s)) return "#";
  try { return new URL(s).protocol === "https:" ? s : "#"; } catch (e) { return "#"; }
};
const host = (u) => { try { return new URL(u).hostname.replace("www.", ""); } catch (e) { return "kilde"; } };
const pct = (x) => x == null ? "–" : Math.round(x * 100) + " %";
const kr = (n) => n == null ? "–" : n.toLocaleString("nb-NO") + " kr";
const norm = (s) => String(s || "").toLowerCase().normalize("NFC").replace(/\s+/g, " ").trim();
const dd = (d) => {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(d || "");
  return m ? `${m[3]}.${m[2]}.${m[1].slice(2)}` : (d || "");
};
const KIORD = /kunstig intelligens|\bKI\b|\bAI\b|automatiser/i;

let DATA = null;
let SAKER = [];
let KONK = [];

function yrke(kode) {
  return DATA.yrker.find((y) => y.kode === kode);
}

function sok(q) {
  const n = norm(q);
  if (!n || !DATA) return [];
  const treff = new Map();
  const legg = (kode, hvorfor, vekt) => {
    const y = yrke(kode);
    if (!y) return;
    const gammel = treff.get(kode);
    if (!gammel || vekt > gammel.vekt) treff.set(kode, { y, hvorfor, vekt });
  };
  if (DATA.alias[n]) DATA.alias[n].forEach((k, i) => legg(k, "Vanlig søkeord", 100 - i));
  DATA.yrker.forEach((y) => {
    const navn = norm(y.navn);
    if (navn === n) legg(y.kode, "STYRK-08", 90);
    else if (navn.startsWith(n) || navn.includes(n)) legg(y.kode, "STYRK-08", 70);
  });
  DATA.titler.forEach((t) => {
    const navn = norm(t.t);
    if (navn === n) legg(t.k, t.t, 85);
    else if (navn.startsWith(n) || navn.includes(n)) legg(t.k, t.t, 60);
  });
  return [...treff.values()].sort((a, b) => b.vekt - a.vekt || a.y.navn.localeCompare(b.y.navn, "nb")).slice(0, 12);
}

function visTreff(liste) {
  const ul = $("#treff");
  if (!liste.length) {
    ul.hidden = false;
    ul.innerHTML = "<li><button type=\"button\" disabled>Ingen yrker traff søket. Prøv en kortere tittel, for eksempel «lærer» eller «sykepleier».</button></li>";
    return;
  }
  ul.hidden = false;
  ul.innerHTML = liste.map((t) =>
    `<li><button type="button" data-kode="${esc(t.y.kode)}"><b>${esc(t.y.navn)}</b><br><small>STYRK-08 ${esc(t.y.kode)} · ${esc(t.hvorfor)}</small></button></li>`
  ).join("");
}

function sakstekst(s) {
  return [s.sektor, s.selskap, s.oppsummering, s.kommentar, s.omfang].map((x) => x || "").join(" ");
}

function kilderNevnerKi(s) {
  return KIORD.test(sakstekst(s));
}

function sakerFor(y) {
  const n = y.naering || {};
  const nokler = n.nokler || [];
  const starter = n.sektor_start || [];
  return SAKER.filter((s) => {
    const sektor = s.sektor || "";
    if (starter.some((p) => sektor === p || sektor.startsWith(p + " ") || sektor.startsWith(p + " /"))) return true;
    const blob = norm((s.sektor || "") + " " + (s.selskap || ""));
    return nokler.some((k) => blob.includes(norm(k)));
  }).sort((a, b) => String(b.dato || "").localeCompare(String(a.dato || "")));
}

function konkurserFor(y) {
  const nace = (y.naering && y.naering.nace) || [];
  return KONK.filter((e) => nace.some((p) => String(e.naeringskode || "").startsWith(p)))
    .sort((a, b) => String(b.dato || "").localeCompare(String(a.dato || "")));
}

function lonnTekst(y) {
  if (y.lonn_median != null) return kr(y.lonn_median);
  if (y.lonn_merke === ":") return "Skjult hos SSB";
  if (y.lonn_merke === ".") return "Ikke publisert";
  return "Ikke oppgitt";
}

function visYrke(kode) {
  const y = yrke(kode);
  const rot = $("#resultat");
  if (!y) {
    rot.hidden = false;
    rot.innerHTML = "<div class=\"panel\"><p>Fant ikke yrket i datasettet.</p></div>";
    return;
  }
  $("#treff").hidden = true;
  const saker = sakerFor(y);
  const konk = konkurserFor(y);
  const medTall = saker.filter((s) => typeof s.antall === "number").length;
  const andel = y.andel_oppgaver_med_bruk;
  const eksp = y.eksponering;
  const soc = (y.soc || []).map((s) => `${s.kode} ${s.tittel || ""}`.trim()).join("; ");
  const oppgaver = (y.topp_oppgaver || []).length
    ? `<ul class="oppgaver">${y.topp_oppgaver.map((t) =>
        `<li><span class="nb">${esc(t.tekst)}</span><span class="en">O*NET-original · oppgaveskår ${esc(String(t.penetrasjon).replace(".", ","))}${t.type && t.type !== "n/a" ? " · " + esc(t.type === "Core" ? "kjerneoppgave" : "tilleggsoppgave") : ""}</span><div class="meter" aria-hidden="true"><i style="width:${Math.max(2, Math.round((t.penetrasjon || 0) * 100))}%"></i></div></li>`
      ).join("")}</ul>`
    : "<p class=\"note\">Ingen av de koblede O*NET-oppgavene har registrert KI-bruk i dette uttrekket.</p>";

  const sakHtml = saker.length
    ? `<ul class="kuttliste">${saker.slice(0, 8).map((s) => {
        const kilde = (s.kilder || [])[0];
        const href = httpsUrl(kilde);
        const ki = kilderNevnerKi(s)
          ? `<br><small>Kildeteksten hos Jobbkutt nevner KI, kunstig intelligens eller automatisering. Det er ikke det samme som at KI alene forklarer kuttet.</small>`
          : "";
        return `<li><b>${esc(s.selskap)}</b> · ${esc(s.status || "")} · ${esc(s.antall == null ? "antall ikke oppgitt" : s.antall + (s.enhet ? " " + s.enhet : ""))}<br><small>${esc(dd(s.dato))} · ${esc(s.sektor || "")}</small><br>${esc(s.oppsummering || "")}${ki}<br><span class="src">${href === "#" ? "" : `<a href="${esc(href)}" target="_blank" rel="noopener">${esc(host(href))}</a>`}</span></li>`;
      }).join("")}</ul>${saker.length > 8 ? `<p class="note">Viser 8 av ${saker.length} saker. Hele listen ligger under Saker på forsiden.</p>` : ""}`
    : "<p class=\"note\">Ingen registrerte nedbemannings- eller permitteringssaker traff den omtrentlige næringskoblingen for dette yrket.</p>";

  const konkHtml = konk.length
    ? `<ul class="kuttliste">${konk.slice(0, 8).map((e) => {
        const href = httpsUrl(e.kilde);
        return `<li><b>${href === "#" ? esc(e.navn) : `<a href="${esc(href)}" target="_blank" rel="noopener">${esc(e.navn)}</a>`}</b> · ${esc(e.type || "")} · ${esc(e.antallAnsatte == null ? "–" : e.antallAnsatte + " reg. ansatte")}<br><small>${esc(dd(e.dato))} · ${esc(e.bransje || "")} · ${esc(e.kommune || "")}</small></li>`;
      }).join("")}</ul>${konk.length > 8 ? `<p class="note">Viser 8 av ${konk.length} konkurser eller avviklinger.</p>` : ""}`
    : "<p class=\"note\">Ingen konkurser eller avviklinger i Brreg-uttrekket traff næringskodene som er koblet til yrket.</p>";

  rot.hidden = false;
  rot.innerHTML = `
    <div class="panel" style="margin-top:8px">
      <p class="note">STYRK-08 ${esc(y.kode)} · ${esc(y.felt || "")}${y.isco_tilnaermet ? " · Koblingen til ISCO-08 er tilnærmet, fordi STYRK-08 deler denne gruppen finere." : ""}</p>
      <h2>${esc(y.navn)}</h2>
      <div class="cards">
        <div class="card"><div class="n">${esc(pct(andel))}</div><div class="l">av oppgavene har observert KI-bruk</div><div class="meter"><i style="width:${andel == null ? 0 : Math.round(andel * 100)}%"></i></div></div>
        <div class="card"><div class="n">${esc(pct(eksp))}</div><div class="l">observert eksponering hos Anthropic</div><div class="meter"><i style="width:${eksp == null ? 0 : Math.round(eksp * 100)}%"></i></div></div>
        <div class="card"><div class="n">${esc(lonnTekst(y))}</div><div class="l">median månedslønn ${esc(DATA.meta.lonn_aar)} (SSB)</div></div>
        <div class="card"><div class="n">${esc(String(saker.length))}</div><div class="l">saker i omtrentlig tilknyttet næring</div></div>
      </div>
      <div class="ki-forbehold">Eksponeringstallet er et anslag på oppgavebruk. Det er ikke en spådom om at jobben forsvinner.</div>
      <p class="note">${y.oppgaver_med_bruk || 0} av ${y.oppgaver_totalt || 0} koblede O*NET-oppgaver har oppgaveskår over null. Lønnen er median månedslønn for yrket, ikke årslønn og ikke lønn etter skatt.</p>
    </div>
    <div class="grid2">
      <div class="panel">
        <h2>Oppgaver der KI-bruk er registrert</h2>
        <p class="note">Listen viser oppgavene med høyest oppgaveskår blant yrkets O*NET-oppgaver. Teksten er O*NET-originalen på engelsk.</p>
        ${oppgaver}
      </div>
      <div class="panel">
        <h2>Kobling til amerikanske yrkeskoder</h2>
        <p>${soc ? esc(soc) : "Ingen SOC-kode ble koblet."}</p>
        <p class="note">Norske STYRK-08-koder følger ISCO-08. ISCO-08 er koblet videre til SOC og O*NET. Når flere koder treffer, er eksponeringen et gjennomsnitt.</p>
        <h2 style="margin-top:16px">Omtrentlig næring</h2>
        <p>${esc((y.naering && y.naering.etikett) || "Ukjent")}</p>
        <p class="note">Kartleggingen er omtrentlig. Jobbkutt-sakene har sektor, ikke yrke. Konkursene har næringskode.</p>
      </div>
    </div>
    <div class="panel" style="margin-top:14px">
      <h2>Nedbemanninger og permitteringer i tilknyttet næring</h2>
      <p class="note">Kartleggingen er omtrentlig. Tallene under sier ikke at KI forårsaket kuttene. ${esc(String(saker.length))} saker traff koblingen, og ${esc(String(medTall))} av dem har et oppgitt antall. Antallene summeres ikke, fordi kildene blander ansatte, stillinger og årsverk.</p>
      ${sakHtml}
    </div>
    <div class="panel" style="margin-top:14px">
      <h2>Konkurser og avviklinger i tilknyttet næring</h2>
      <p class="note">Kartleggingen er omtrentlig og bygger på næringskode. Registrerte ansatte er siste tall i Brønnøysundregistrene, ikke nødvendigvis antall som mistet jobben.</p>
      ${konkHtml}
    </div>`;
  history.replaceState(null, "", "#" + y.kode);
  rot.scrollIntoView({ behavior: "smooth", block: "start" });
}

function kjorSok(q) {
  const liste = sok(q);
  if (liste.length === 1 && (norm(liste[0].y.navn) === norm(q) || (DATA.alias[norm(q)] || []).length === 1)) {
    visYrke(liste[0].y.kode);
    return;
  }
  visTreff(liste);
  $("#resultat").hidden = true;
}

$("#chips").innerHTML = VANLIGE.map(([navn, q]) => `<button type="button" data-q="${esc(q)}">${esc(navn)}</button>`).join("");
$("#chips").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  $("#q").value = b.dataset.q;
  kjorSok(b.dataset.q);
});
$("#treff").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-kode]");
  if (b) visYrke(b.dataset.kode);
});
$("#kisok").addEventListener("submit", (e) => {
  e.preventDefault();
  kjorSok($("#q").value);
});
$("#q").addEventListener("input", () => {
  const q = $("#q").value;
  if (norm(q).length < 2) { $("#treff").hidden = true; return; }
  visTreff(sok(q));
});

Promise.all([
  fetch("data/ki-yrker.json", { cache: "no-cache" }).then((r) => r.json()),
  fetch("data/cases.json", { cache: "no-cache" }).then((r) => r.json()),
  fetch("data/brreg.json", { cache: "no-cache" }).then((r) => r.json())
]).then(([ki, saker, brreg]) => {
  DATA = ki;
  SAKER = saker.saker || [];
  KONK = brreg.enheter || [];
  const hash = (location.hash || "").slice(1);
  if (/^\d{4}$/.test(hash)) visYrke(hash);
}).catch(() => {
  $("#resultat").hidden = false;
  $("#resultat").innerHTML = "<div class=\"panel\"><p>Kunne ikke laste datasettet. Prøv å laste siden på nytt.</p></div>";
});
