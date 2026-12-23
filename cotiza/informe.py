"""Vista local de cotejo. Solo contiene los datos de la cotización y sus cálculos."""
from base64 import b64encode
from decimal import Decimal
from hashlib import sha256
from html import escape
from pathlib import Path
import re

from .control import redondear


def _texto(valor):
    return escape(str(valor)) if valor not in (None, "") else "—"


def _numero(valor, minimo=2, signo=False):
    if valor in (None, ""):
        return "—"
    n = Decimal(valor)
    entero, _, decimales = format(abs(n), ",f").partition(".")
    decimales = decimales.rstrip("0").ljust(minimo, "0")
    prefijo = "−" if n < 0 else "+" if n and signo else ""
    return prefijo + entero + ("." + decimales if decimales else "")


def _diferencia(calculado, fuente):
    if fuente in (None, "") or calculado in (None, ""):
        return "—"
    delta = Decimal(calculado) - Decimal(fuente)
    if not delta:
        return "0.00"
    return f'<strong class="delta">{_numero(delta, signo=True)}</strong>'


def _importes(cab, origen, control):
    calculo = control["calculado"]
    conceptos = [
        ("subtotal", "Costo directo"), ("gastos", "Gastos generales"), ("utilidad", "Utilidad"),
        ("descuento", "Descuento"), ("total", "Total sin IGV"), ("igv", "IGV"),
        ("total_con_igv", "Total con IGV"),
    ]
    lineas = []
    for clave, nombre in conceptos:
        dato, resultado = origen.get(clave), calculo.get(clave)
        if clave == "descuento" and not dato and not Decimal(cab.get(clave) or 0):
            continue
        if dato in (None, "") and resultado in (None, ""):
            continue
        if clave in {"gastos", "utilidad", "descuento", "igv"} and cab.get(clave) not in (None, ""):
            nombre += f' <small>{_numero(cab[clave], 0)} %</small>'
        clase = ' class="total"' if clave in {"total", "total_con_igv"} else ""
        lineas.append(f"""<tr{clase}><th scope="row">{nombre}</th>
            <td data-label="Archivo">{_numero(dato)}</td>
            <td data-label="Cálculo">{_numero(resultado)}</td>
            <td data-label="Diferencia">{_diferencia(resultado, dato)}</td></tr>""")
    suma = control["parciales"]
    diferencia = _diferencia(suma, origen.get("subtotal"))
    cambio = ""
    moneda = "US$" if cab.get("moneda_origen") == "USD" else "S/"
    if moneda == "S/" and cab.get("moneda") == "DOLARES_AMERICANOS" and cab.get("valor_cambio"):
        tasa = Decimal(cab["valor_cambio"])
        usd = redondear(Decimal(calculo["total"]) / tasa)
        cambio = f'<p>Total sin IGV a S/ {_numero(tasa)} por dólar: <b>US$ {_numero(usd)}</b></p>'
    return f"""
    <section id="importes" class="panel">
      <h2>Importes en soles</h2>
      <table class="costos" aria-label="Importes en soles">
        <thead><tr><th>Concepto</th><th>Archivo</th><th>Cálculo</th><th>Diferencia</th></tr></thead>
        <tbody>{''.join(lineas)}</tbody>
      </table>
      <div class="compara">
        <div><span>Suma de parciales del archivo</span><b>{moneda} {_numero(suma)}</b></div>
        <div><span>Suma menos costo directo declarado</span><b>{diferencia}</b></div>
      </div>
      {cambio}
      <p class="nota">El cálculo suma los metrados por sus precios unitarios antes de redondear.
      En las tablas, la diferencia es el cálculo menos el importe del archivo.</p>
    </section>"""


def _datos(cab, avisos):
    etiquetas = [
        ("cliente", "Cliente"), ("ruc", "RUC"), ("solicitante", "Solicitante"),
        ("area", "Área"), ("sede", "Sede"), ("pago", "Condición de pago"),
        ("validez", "Validez en días"), ("entrega", "Entrega en días"),
        ("garantia_meses", "Garantía en meses"), ("observacion", "Observaciones"),
    ]
    filas = "".join(f"<dt>{nombre}</dt><dd>{_texto(cab.get(clave))}</dd>"
                    for clave, nombre in etiquetas if cab.get(clave) or clave in {"cliente", "ruc"})
    notas = ""
    if avisos:
        puntos = "".join(f"<li>{_texto(a)}</li>" for a in avisos)
        notas = f"""<details class="avisos" open>
          <summary>Por revisar ({len(avisos)})</summary><ul>{puntos}</ul>
        </details>"""
    return f'<section class="panel"><h2>Datos de la cotización</h2><dl>{filas}</dl>{notas}</section>'


def _pagina(fila):
    if fila.get("pagina"):
        return str(fila["pagina"])
    marca = re.search(r"\bp[áa]g(?:ina)?\.?\s*(\d+)", fila.get("origen", ""), re.I)
    return marca[1] if marca else ""


def _fila(i, fila, diferente, par, erp):
    um_origen = f'<small>Original {_texto(fila["um_origen"])}</small>' if fila.get("um_origen") else ""
    cantidad, precio = Decimal(fila["cantidad"]), Decimal(fila["precio"])
    parcial = fila["subtotal"]
    calculado = redondear(cantidad * precio)
    importe_erp = erp.get(str(i))
    etiqueta_erp = f'<small class="delta">ERP {_numero(importe_erp)}</small>' if importe_erp is not None else ""
    origen = fila.get("origen") or (f'Pág. {_pagina(fila)}' if _pagina(fila) else "")
    marca = f'<small class="par">Coincide con fila {par}</small>' if par else ""
    grupo = _texto(fila.get("agrupador"))
    codigo = f'<small>Cód. {_texto(fila["codigo"])}</small>' if fila.get("codigo") else ""
    # Mantenemos hasta diez decimales de origen para sumar los resultados de un filtro.
    importe = int(Decimal(parcial) * 10**10)
    return f"""<tr data-dif="{int(diferente)}" data-par="{int(bool(par))}" data-erp="{int(bool(etiqueta_erp))}"
       data-cambio="{int(bool(um_origen))}" data-um="{_texto(fila['um'])}" data-pag="{escape(_pagina(fila))}" data-grupo="{grupo}" data-importe="{importe}">
       <th scope="row">{_texto(fila.get('item'))}<small>Fila {i}</small>{marca}</th>
       <td class="grupo">{grupo}{codigo}</td>
       <td class="descripcion">{_texto(fila['descripcion'])}<small>{escape(origen)}</small></td>
       <td data-label="UM">{_texto(fila['um'])}{um_origen}</td>
       <td data-label="Metrado">{_numero(cantidad)}</td>
       <td data-label="P. unitario">{_numero(precio)}</td>
       <td data-label="Archivo">{_numero(parcial)}</td>
       <td data-label="Cálculo">{_numero(calculado)}{etiqueta_erp}</td>
       <td data-label="Diferencia">{_diferencia(calculado, parcial)}</td>
    </tr>"""


def _selector(campo, titulo, valores, prefijo=""):
    if not valores:
        return ""
    opciones = "".join(f'<option value="{escape(v)}">{prefijo}{escape(v)}</option>' for v in valores)
    return f'<select id="{campo}" aria-label="{titulo}"><option value="">{titulo}</option>{opciones}</select>'


def _referencia(cotejo):
    if not cotejo:
        return ""
    datos=cotejo["datos"]
    def celda(f):
        if not f:
            return "—"
        return (f"<b>{_texto(f['agrupador'])}</b><br>{_texto(f['descripcion'])}"
                f"<small>{_texto(f['codigo'])} · {_numero(f['cantidad'])} {_texto(f['um'])}"
                f" × S/ {_numero(f['precio'])}</small>")
    cambios = []
    for n, original, fuente, estado in cotejo["filas"]:
        if estado=="Coincide":
            continue
        cambios.append(f"""<tr><th>{_texto(n)}</th><td>{celda(original)}</td>
            <td>{_texto(fuente['item'] if fuente else '')}</td><td>{celda(fuente)}</td>
            <td>{_texto(estado)}</td></tr>""")
    return f"""<section class="panel" id="ficha">
      <h2>Comparación con la ficha guardada</h2>
      <p>Consulta del {_texto(cotejo['consulta'])} · {cotejo['cantidad']} partidas en el ERP.
      La ficha del {_texto(datos['Fecha'])} tiene {_numero(datos['CostoIndirecto'],0)} % de gastos generales,
      {_numero(datos['Utilidad'],0)} % de utilidad y un total sin IGV de
      <b>S/ {_numero(datos['TotalAfecto'])}</b>.</p>
      <p>{cotejo['coinciden']} filas coinciden por cantidad, precio y orden.
      De ellas, {cotejo['grupos']} tienen el mismo agrupador al normalizar espacios, signos y tildes.</p>
      <details><summary>Revisar diferencias y filas sin par ({len(cambios)})</summary>
      <p class="nota">La asociación es orientativa. Puede haber cantidades y precios repetidos.
      Solo se compara el tramo digitado, sin tomar los datos de la ficha para modificar el presupuesto.</p>
      <div class="comparacion"><table><thead><tr><th>Fila ERP</th><th>Guardado en el ERP</th>
      <th>Ítem</th><th>Archivo de origen</th><th>Revisar</th></tr></thead>
      <tbody>{''.join(cambios)}</tbody></table></div></details></section>"""


def _partidas(partidas, control, moneda="S/"):
    diferencias = set(control["diferencias"])
    pares = {}
    for a, b in control["repetidas"]:
        pares.setdefault(a, b)
        pares[b] = a
    unidades = sorted({p["um"] for p in partidas})
    grupos = list(dict.fromkeys(p["agrupador"] for p in partidas if p.get("agrupador")))
    paginas = list(dict.fromkeys(_pagina(p) for p in partidas if _pagina(p)))
    erp = control.get("erp", {})
    filtro_erp = f'<option value="erp">Diferencias en ERP ({len(erp)})</option>' if erp else ""
    cambios = sum(bool(p.get("um_origen")) for p in partidas)
    filtro_um = f'<option value="cambio">Cambio de M a M2 ({cambios})</option>' if cambios else ""
    filas = "".join(_fila(i, p, i in diferencias, pares.get(i),erp) for i, p in enumerate(partidas, 1))
    return f"""
    <section id="partidas" class="panel">
      <div class="linea"><h2>Partidas</h2><span class="nota">{len(grupos)} agrupadores · Precios y parciales en soles</span></div>
      <form class="controles" role="search">
        <input id="texto" type="search" aria-label="Buscar en las partidas" placeholder="Buscar ítem, código o descripción">
        <select id="ver" aria-label="Filtrar por revisión">
          <option value="">Todas las partidas</option>
          {filtro_um}
          <option value="dif">Diferencias de cálculo ({len(diferencias)})</option>
          {filtro_erp}
          <option value="par">Repetidas ({len(pares)})</option>
        </select>
        {_selector("pag", "Todas las páginas", paginas, "Pág. ")}
        {_selector("um", "Todas las UM", unidades)}
        {_selector("grupo", "Todos los agrupadores", grupos)}
        <button type="reset">Limpiar filtros</button>
      </form>
      <div id="seleccion" class="linea" aria-live="polite">
        <span id="conteo">{len(partidas)} partidas</span>
        <span>Suma de parciales visibles del archivo <b id="suma">{moneda} {_numero(control['parciales'])}</b></span>
      </div>
      <div class="lista" tabindex="0" role="region" aria-label="Detalle de las partidas">
        <table aria-label="Partidas de servicio">
          <thead><tr><th>Ítem</th><th>Agrupador</th><th>Descripción y origen</th>
          <th>UM</th><th>Metrado</th><th>P. unitario</th><th>Archivo</th><th>Cálculo</th><th>Diferencia</th></tr></thead>
          <tbody>{filas}</tbody>
        </table>
        <p id="vacio" hidden>Ninguna partida coincide con los filtros.</p>
      </div>
    </section>"""


_JS = r"""
const porId = id => document.getElementById(id);
const texto = s => s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
const formulario = document.querySelector("form");
const registros = Array.from(document.querySelectorAll(".lista tbody tr"), fila => ({
  fila, datos: fila.dataset, contenido: texto(fila.textContent), importe: BigInt(fila.dataset.importe)
}));
function filtrar() {
  const palabras = texto(porId("texto").value.trim()).split(/\s+/);
  const modo = porId("ver").value;
  const pag = porId("pag")?.value;
  const um = porId("um")?.value;
  const grupo = porId("grupo")?.value;
  let suma = 0n, visibles = 0;
  for (const {fila, datos, contenido, importe} of registros) {
    const ver = (!modo || datos[modo] === "1") && (!pag || pag === datos.pag)
      && (!um || um === datos.um) && (!grupo || grupo === datos.grupo)
      && palabras.every(p => contenido.includes(p));
    if (fila.hidden === ver) fila.hidden = !ver;
    if (ver) { suma += importe; visibles++; }
  }
  const cents = (suma + 50000000n) / 100000000n;
  porId("suma").textContent = document.body.dataset.moneda + " " + (cents/100n).toLocaleString("en-US") + "." +
    String(cents%100n).padStart(2, "0");
  porId("conteo").textContent = visibles + " de " + registros.length + " partidas";
  porId("vacio").hidden = visibles !== 0;
  document.querySelector(".lista").scrollTop = 0;
}
formulario.addEventListener("submit", e => e.preventDefault());
formulario.addEventListener("input", filtrar);
formulario.addEventListener("reset", () => requestAnimationFrame(filtrar));
porId("imprimir").addEventListener("click", () => window.print());
filtrar();
"""


def guardar_informe(doc, control, destino: Path):
    """Escribe un HTML autónomo. El contenido del archivo nunca se interpreta como código."""
    cab = doc["cabecera"]
    moneda = "US$" if cab.get("moneda_origen") == "USD" else "S/"
    numero = cab.get("cotizacion") or cab.get("codigo") or ""
    titulo = "Cotización " + escape(str(numero))
    codigo = cab.get("codigo") if cab.get("cotizacion") else ""
    referencia = " · ".join(_texto(t) for t in [codigo, cab.get("fecha")] if t)
    hash_js = b64encode(sha256(_JS.encode("utf-8")).digest()).decode("ascii")
    html = f"""<!doctype html>
<html lang="es-PE"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none'; form-action 'none'; style-src 'unsafe-inline'; script-src 'sha256-{hash_js}'">
<title>{titulo} · Cotejo de importes</title><style>{_CSS}</style></head>
<body data-moneda="{moneda}"><header><div class="linea">
  <b><svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    stroke-width="1.8" aria-hidden="true"><rect x="3" y="2" width="18" height="20" rx="2"/>
    <path d="M7 7h10M7 12h4M7 17h4M13 16l2 2 4-5"/></svg> Revisión de cotizaciones</b>
  <nav><a href="#importes">Importes</a><a href="#partidas">Partidas</a>
    <button id="imprimir" type="button">Imprimir vista</button></nav>
</div></header>
<main>
  <div class="titulo"><div class="linea"><h1>{titulo}</h1><span>{referencia}</span></div>
    <p>{_texto(cab.get('descripcion'))}</p></div>
  <div class="resumen">
    {_importes(cab, doc['totales'], control)}
    {_datos(cab, control['avisos'])}
  </div>
  {_referencia(control.get('cotejo'))}
  {_partidas(doc['partidas'], control, moneda)}
  <footer>Informe local de revisión. No acredita el registro ni la emisión en el ERP.</footer>
</main>
<script>{_JS}</script></body></html>"""
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(html, encoding="utf-8", newline="\n")
    return destino


_CSS = """
:root { --ink:#18344a; --muted:#566c7b; --teal:#006961; --line:#dae3e8; --warm:#994308;
  color:var(--ink); background:#f2f6f8; font:15px/1.45 "Segoe UI",Arial,sans-serif;
  font-variant-numeric:tabular-nums; color-scheme:light }
* { box-sizing:border-box }
#grupo { max-width:100%; flex:1 1 340px }
#ficha { margin-top:18px }
#ficha p { margin:7px 0 }
#ficha summary { cursor:pointer; font-weight:600; color:var(--teal) }
.comparacion { max-height:60vh; overflow:auto }
.comparacion td,.comparacion th { text-align:left; vertical-align:top; padding:10px; border-bottom:1px solid var(--line) }
.comparacion td:nth-child(even) { min-width:230px; width:38%; white-space:normal }
.comparacion small { display:block; margin-top:5px; color:var(--muted) }
[hidden] { display:none!important }
body,h1,h2,p,dl,dd { margin:0 }
header { color:white; background:#122f45 }
main,header>div { width:min(1460px,94%); margin:auto }
header>div { padding:14px 0 }
header b,nav,.linea,.controles,.compara { display:flex; align-items:center; gap:12px }
.linea { justify-content:space-between; flex-wrap:wrap }
header svg { color:#73d3c4 }
nav a { color:#f1f6fc; padding:5px; text-decoration:none; font-size:14px }
nav a:hover { text-decoration:underline }
input,button,select { min-width:0; border:1px solid #bdcdd4; background:white;
  color:var(--ink); padding:9px 12px; border-radius:6px; font:inherit; font-size:14px }
button,select { cursor:pointer }
button { font-weight:600; color:var(--teal) }
button:hover { background:#e2f3ee }
header button { background:transparent; color:white; padding:7px 13px; border-color:#7994a5 }
header button:hover { background:#234861 }
:focus-visible { outline:3px solid #168ec0; outline-offset:2px }
.titulo { padding:26px 0 20px }
h1,h2 { font-weight:650; letter-spacing:-.025em; line-height:1.22 }
h1 { font-size:clamp(25px,3vw,34px) }
h2 { font-size:20px }
.titulo span,.nota,small,dt,footer { color:var(--muted) }
.titulo p { margin-top:8px; font-size:15px; overflow-wrap:anywhere }
.resumen { display:grid; grid-template-columns:minmax(570px,1.45fr) minmax(320px,1fr); gap:18px }
.panel { min-width:0; border-radius:12px; border:1px solid var(--line); background:white;
  padding:22px; scroll-margin-top:14px; box-shadow:0 2px 4px #12334706 }
table { width:100%; border-collapse:collapse; font-size:14px }
th,td { padding:9px; text-align:right; border-bottom:1px solid var(--line); vertical-align:top }
th { text-align:left; font-weight:600 }
thead th { text-align:right; font-size:13px; color:var(--muted); background:#f5f8f9; white-space:nowrap }
thead th:first-child,.lista thead th:nth-child(-n+3) { text-align:left }
.costos { margin:16px 0 }
.costos small { margin-left:4px; font-size:13px; font-weight:400 }
.costos .total { color:var(--teal); background:#e9f6f2; font-weight:650 }
.compara { align-items:stretch; border-left:3px solid #37978d; padding-left:12px; margin:15px 0 }
.compara>div { flex:1 }
.compara span { display:block; color:var(--muted); font-size:13px }
.compara b { display:block; margin-top:2px; font-weight:650; font-size:18px }
.nota,footer { font-size:13px }
p.nota { margin-top:9px }
dl { display:grid; grid-template-columns:minmax(95px,31%) 1fr; row-gap:8px; column-gap:12px;
  margin:16px 0; font-size:14px }
dd,.descripcion { white-space:pre-wrap; overflow-wrap:anywhere }
.avisos { border-radius:7px; padding:10px 13px; font-size:14px; background:#fff5e4; color:#733b0d }
summary { cursor:pointer; font-weight:650 }
ul { margin:8px 0 0; padding-left:19px; overflow-wrap:anywhere }
li+li { margin-top:5px }
#partidas { margin-top:18px }
.controles { flex-wrap:wrap; gap:8px; margin:17px 0 10px }
input { flex:1 1 240px }
#seleccion { padding:6px 0 14px; font-size:14px; color:var(--muted) }
#seleccion b { margin-left:6px; color:var(--ink) }
.lista { border:1px solid var(--line); border-radius:7px; overflow:auto; max-height:74vh }
.lista table { border-collapse:separate; border-spacing:0; font-size:13px }
.lista thead th { position:sticky; top:0; color:white; background:#24485c }
.lista th,.lista td { padding:11px 9px }
.lista tbody th { width:9%; overflow-wrap:anywhere }
.grupo,.descripcion { text-align:left; overflow-wrap:anywhere }
.grupo { width:17%; min-width:130px; color:var(--muted) }
.descripcion { width:30%; min-width:185px }
.lista small { display:block; margin-top:4px; font-size:12px; font-weight:400 }
.lista tr:nth-child(even) { background:#f7fafb }
.lista tr[data-dif="1"] { background:#fff6e9 }
.lista tr[data-dif="1"] th { border-left:3px solid #d17325 }
.lista tbody tr:hover { background:#eaf5f4 }
.delta { font-weight:650; color:var(--warm) }
.lista .par { color:#6445a0; font-weight:600 }
#vacio,footer { text-align:center; padding:25px 0 }
@media screen and (max-width:1050px) {
  .resumen { grid-template-columns:1fr }
  .lista { max-height:none; border-radius:0; border-width:1px 0 0 }
  .lista table,.lista tbody { display:block }
  .lista thead { display:none }
  .lista tr { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); border-bottom:1px solid #a9bcc8; padding:10px 0 }
  .lista tbody th,.lista td { min-width:0; width:auto; padding:6px 8px; border:none; text-align:left; overflow-wrap:anywhere }
  .grupo { grid-column:span 2 }
  .descripcion { grid-column:span 3; font-size:14px }
  .lista td[data-label]::before { content:attr(data-label); display:block; color:var(--muted); font-size:12px }
}
@media screen and (max-width:650px) {
  .titulo { padding:16px 0 }
  .panel { padding:14px }
  .linea { gap:6px }
  nav a { display:none }
  .costos,.costos tbody { display:block }
  .costos thead { display:none }
  .costos tr { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); border-bottom:1px solid var(--line) }
  .costos th { grid-column:span 3 }
  .costos td,.costos th { padding:5px; border:none; text-align:left; overflow-wrap:anywhere }
  .costos td { font-size:13px }
  .costos td::before { content:attr(data-label); display:block; color:var(--muted); font-size:12px; font-weight:400 }
  .compara { flex-direction:column; gap:6px }
  .controles>* { flex:1 1 44% }
  .controles input { flex-basis:100% }
  #seleccion b { display:block; margin:0 }
}
@media screen and (max-width:390px) {
  .costos tr { display:block }
  .costos td { display:flex; justify-content:space-between }
  .controles>* { flex-basis:100% }
}
@page { size:A4 landscape; margin:10mm }
@media print {
  :root { background:white; color:black }
  header,.controles,footer { display:none }
  main { width:100% }
  .titulo { padding:0 0 10px }
  h1 { font-size:18pt }
  h2 { font-size:12pt }
  .panel { border:0; box-shadow:none; padding:0 }
  ul,.lista { overflow:visible; max-height:none }
  tr { break-inside:avoid }
  .lista thead th { position:static; color:black }
  .lista table,.lista thead th,.lista small,.costos,dl,.avisos { font-size:8pt }
  .lista th,.lista td,.costos th,.costos td { padding:4px }
  .descripcion,.grupo { min-width:0 }
}
"""
