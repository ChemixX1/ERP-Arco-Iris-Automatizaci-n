// Se ejecuta exclusivamente en el formulario vacío de un navegador temporal.
datos => {
  "use strict";
  const {cab, filas, cliente, area, avisos, esperado} = datos;
  const buscar = id => {
    const elemento = document.getElementById(id);
    if (!elemento) throw Error("Cambió el formulario. Falta " + id);
    return elemento;
  };
  const tabla = buscar("tblDetalle").tBodies[0];
  if (location.pathname !== "/Venta/CotizacionServicio/Nuevo" ||
      !window.nuevo || !Array.isArray(nuevo.Detalles) || nuevo.Detalles.length ||
      tabla.rows.length || nuevo.Id || document.getElementById("Id"))
    throw Error("Solo se admite un formulario nuevo y vacío.");
  const cancelar = e => {e.preventDefault(); e.stopImmediatePropagation();};
  document.addEventListener("submit", cancelar, true);
  const guardar = buscar("btnGuardar");
  guardar.addEventListener("click", cancelar, true);
  guardar.hidden = true;
  guardar.style.setProperty("display","none","important");
  function escribir(id, valor) {
    if(valor === undefined || valor === null || valor === "") return;
    const campo = buscar(id);
    campo.value = String(valor);
    if(campo.value !== String(valor).replace(/\r\n?/g,"\n")) throw Error("Campo rechazado " + id);
  }
  if (cliente) SetCliente(cliente);
  if (area) SetArea(area);
  for(const [campo,valor] of Object.entries({
    Fecha:cab.fecha, FechaInicio:cab.fecha_inicio, FechaFin:cab.fecha_fin,
    Validez:cab.validez, TiempoEntrega:cab.entrega, TiempoGarantia:cab.garantia_meses,
    Solicitante:cab.solicitante, AreaSolicitante:cab.area_solicitante,
    CompradorResponsable:cab.comprador, NroSolicitudPedido:cab.pedido,
    NroPeticionOferta:cab.oferta, Descripcion:cab.descripcion, Garantia:cab.garantia,
    Observacion:cab.observacion, Descuento:cab.descuento,
    CostoIndirecto:cab.gastos, Utilidad:cab.utilidad
  })) escribir(campo,valor);
  const seleccionar = (id,etiqueta) => {
    const lista=buscar(id);
    const op=[...lista.options].find(o=>o.text.trim().toUpperCase()===etiqueta.toUpperCase());
    lista.selectedIndex=op ? op.index : -1;
    if(!op) avisos.push("Seleccionar " + id + " (" + (etiqueta || "sin dato") + ").");
  };
  if(cab.sede) seleccionar("SedeId",cab.sede);
  seleccionar("TipoDocumento",cab.tipo_documento || (/factura/i.test(cab.pago||"")?"FACTURA":""));
  const dias=(cab.pago||"").match(/(\d+)\s*d[ií]as/i);
  seleccionar("CondicionPago",dias ? "CREDITO_"+dias[1]+"_DIAS" : (cab.pago||""));
  seleccionar("TipoCambio",cab.moneda||"");
  $("#TipoCambio").trigger("change");
  if (cab.moneda==="DOLARES_AMERICANOS") escribir("ValorCambio",cab.valor_cambio);
  // Obtenemos una sola plantilla del ERP. Los datos se insertan como valores, nunca como HTML.
  $("#btnNuevoDetalle").trigger("click");
  if(tabla.rows.length!==1 || nuevo.Detalles.length) throw Error("Cambió la forma de agregar partidas.");
  const plantilla=tabla.rows[0];
  plantilla.remove();
  // El ancho del navegador decide los cortes visuales, no se insertan retornos.
  const estilos = document.createElement("style");
  estilos.textContent = "#tblDetalle textarea.descripcion{display:block;box-sizing:border-box;"+
    "width:100%;min-width:245px;min-height:39px;max-height:none;line-height:1.45;"+
    "padding:7px 9px;white-space:pre-wrap;word-break:normal;overflow-wrap:anywhere;"+
    "text-align:left;resize:none;field-sizing:content;height:auto;overflow-y:hidden;}";
  document.head.append(estilos);
  plantilla.querySelector("textarea.descripcion").rows=1;
  const lote=document.createDocumentFragment();
  filas.forEach((f,i)=>{
    const fila=plantilla.cloneNode(true);
    fila.id="_precarga_"+i;
    fila.dataset.precio=f.precio;
    for (const [campo,valor] of Object.entries({
      codigo:f.codigo,agrupador:f.agrupador,descripcion:f.descripcion,
      cantidad:f.cantidad,unidadmedida:f.um
    })) fila.querySelector("."+campo).value=valor||"";
    // El campo nativo es estrecho. Mostrar el texto completo sin cambiar el modelo.
    const agrupador=fila.querySelector("input.agrupador");
    const rotulo=document.createElement("div");
    rotulo.style.cssText="font:600 12px/1.35 Arial;color:#17456c;white-space:normal;overflow-wrap:anywhere;margin:4px 0";
    rotulo.textContent=agrupador.value;
    agrupador.title=agrupador.value;
    if(agrupador.value) {
      agrupador.hidden=true;
      agrupador.style.display="none";
      rotulo.tabIndex=0;
      rotulo.setAttribute("role","button");
      rotulo.title="Ver o ajustar el agrupador temporal";
      rotulo.style.cursor="text";
      const editar=()=>{
        rotulo.hidden=true;
        agrupador.hidden=false;
        agrupador.style.display="";
        agrupador.focus();
      };
      rotulo.addEventListener("click",editar);
      rotulo.addEventListener("keydown",e=>{if(e.key==="Enter" || e.key===" "){e.preventDefault(); editar();}});
      agrupador.addEventListener("blur",()=>{
        if(!agrupador.value) return;
        rotulo.hidden=false;
        agrupador.hidden=true;
        agrupador.style.display="none";
      });
    }
    agrupador.addEventListener("input",()=>{ rotulo.textContent=agrupador.title=agrupador.value; });
    agrupador.before(rotulo);
    fila.title="Ítem "+f.item+" · "+(f.origen||"Excel / informe");
    if(f.um_origen) {
      const um=fila.querySelector("input.unidadmedida");
      um.title="Unidad original "+f.um_origen+" · Revisar metrado";
      um.style.backgroundColor="#d3f4ed";
    }
    if(f.revisar) {
      fila.style.backgroundColor="#fff0ce";
      fila.title+=" · Parcial del archivo "+f.subtotal;
    }
    lote.append(fila);
    nuevo.Detalles.push({
      id:fila.id,cargos:[],materiales:[],equipos:[],transportes:[],viaticos:[],seguros:[],
      proveedores:[],otros:[{item:1,descripcion:f.descripcion.replace(/\s+/g," ").trim(),precio:f.precio}]
    });
  });
  tabla.append(lote);
  const cajas = Array.from(tabla.querySelectorAll("textarea.descripcion"));
  function ajustarAltura(lista) {
    for (const el of lista) el.style.height="auto";
    const alturas = lista.map(el => el.scrollHeight + el.offsetHeight - el.clientHeight);
    lista.forEach((el, i) => { el.style.height=(alturas[i]+1)+"px"; });
  }
  if (!CSS.supports("field-sizing", "content")) {
    ajustarAltura(cajas);
    tabla.addEventListener("input",e=>{
      if(e.target.matches("textarea.descripcion")) ajustarAltura([e.target]);
    });
    let previo=0;
    const ajuste=new ResizeObserver(([entrada])=>{
      if(entrada.contentRect.width!==previo) {
        previo=entrada.contentRect.width;
        requestAnimationFrame(()=>ajustarAltura(cajas));
      }
    });
    ajuste.observe(cajas[0]);
  }
  // Al seleccionar, el ERP interpola la descripción de «Otros» en un atributo
  // HTML. Escaparla solo mientras crea el control evita cortar pulgadas o "&".
  // El modelo real y el valor del control conservan todos los signos.
  $(tabla).find("span.seleccionar").on("click",function() {
    const id=this.closest("tr").id;
    const detalle=nuevo.Detalles.find(d=>d.id===id);
    if(!detalle) return;
    const original=detalle.otros;
    const protegido=original.map(o=>({...o, descripcion:String(o.descripcion)
      .replace(/&/g,"&amp;").replace(/"/g,"&quot;").replace(/</g,"&lt;").replace(/>/g,"&gt;")}));
    detalle.otros=protegido;
    const restaurar=()=>{ if(detalle.otros===protegido) detalle.otros=original; };
    $(tabla).one("click",restaurar);
    setTimeout(restaurar,0);
  });
  nuevo.ActualizarDetalle();
  const modelo=nuevo.ObtenerModelo();
  if (modelo.detalles.length!==filas.length || modelo.otros.length!==filas.length ||
      (cliente && String(cliente.id)!==String(modelo.clienteId)) ||
      (area && String(area.id)!==String(modelo.areaId)))
    throw Error("El ERP armó un modelo diferente del esperado.");
  const parciales={};
  filas.forEach((f,i)=>{
    const d=modelo.detalles[i],o=modelo.otros[i];
    if (o.orden!==i || d.orden!==i || d.codigo!==f.codigo || d.agrupador!==f.agrupador ||
        d.descripcion!==f.descripcion.replace(/\r\n?/g,"\n") || d.unidadMedida!==f.um ||
        d.cantidad!==f.cantidad || o.precio!==f.precio || o.descripcion!==f.descripcion.replace(/\s+/g," ").trim() ||
        Number(tabla.rows[i].cells[7].innerText)!==Number(Number(f.precio).toFixed(2)))
      throw Error("No se pudo verificar la partida "+(i+1));
    const importe=tabla.rows[i].cells[9].innerText;
    if(Number(importe)!==Number(f.subtotal)) {
      parciales[i+1]=importe;
      tabla.rows[i].style.backgroundColor="#ffe6c0";
    }
  });
  const distintos=Object.keys(parciales).length;
  if(distintos) avisos.push(distintos+" parciales visibles en la pantalla del ERP difieren del archivo. Incluyen redondeos del navegador.");
  const total=buscar("TotalAfecto").innerText.trim();
  const base=buscar("SubTotal").innerText.trim();
  if (total!==esperado.total || base!==esperado.subtotal)
    avisos.unshift("El redondeo del ERP difiere del control decimal. Verificar importes.");
  const aviso=document.createElement("details");
  aviso.style.cssText="position:fixed;bottom:0;left:0;right:0;z-index:99999;padding:12px 22px;background:#702b11;color:white;font:15px Segoe UI;max-height:40vh;overflow:auto";
  const titulo=document.createElement("summary");
  titulo.style.cursor="pointer";
  titulo.textContent="REVISIÓN LOCAL · Guardado bloqueado · "+filas.length+" partidas · S/ "+Number(total).toLocaleString("en-US",{minimumFractionDigits:2})+" sin IGV · Ver "+avisos.length+" avisos";
  aviso.append(titulo);
  for (const texto of avisos) {
    const div=document.createElement("div"); div.textContent="• "+texto; aviso.append(div);
  }
  document.body.append(aviso);
  document.body.style.paddingBottom="65px";
  const ajustadas=filas.filter(f=>f.um_origen==="M").length;
  const unidades=modelo.detalles.map(d=>d.unidadMedida);
  if(ajustadas && unidades.includes("M")) throw Error("Quedan filas con unidad M.");
  document.title=(ajustadas ? "Revisión M2 | " : "Revisión de partidas | ")+(cab.codigo||"Cotización");
  const recortadas=cajas.filter(c=>c.scrollHeight>c.clientHeight+1);
  if(recortadas.length) ajustarAltura(recortadas);
  if(cajas.some(c=>c.scrollHeight>c.clientHeight+1))
    throw Error("Hay descripciones que no se muestran completas.");
  return {filas:modelo.detalles.length,costos:modelo.otros.length,
          ajustadas,unidades:Object.fromEntries([...new Set(unidades)].map(u=>[u,unidades.filter(t=>t===u).length])),
          descripcionesCompletas:cajas.length,
          agrupadores:new Set(modelo.detalles.map(d=>d.agrupador)).size,
          vacios:modelo.detalles.filter(d=>!d.agrupador.trim()).length,
          distintos,parciales,base,total,avisos,
          area:buscar("Area").value, cliente:buscar("Cliente").value,pago:buscar("CondicionPago").selectedIndex};
}
