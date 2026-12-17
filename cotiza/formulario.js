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
  const lote=document.createDocumentFragment();
  filas.forEach((f,i)=>{
    const fila=plantilla.cloneNode(true);
    fila.id="_precarga_"+i;
    fila.dataset.precio=f.precio;
    for (const [campo,valor] of Object.entries({
      codigo:f.codigo,agrupador:f.agrupador,descripcion:f.descripcion,
      cantidad:f.cantidad,unidadmedida:f.um
    })) fila.querySelector("."+campo).value=valor||"";
    fila.title="Ítem "+f.item+" · "+(f.origen||"Excel / informe");
    if(f.revisar) {
      fila.style.backgroundColor="#fff0ce";
      fila.title+=" · Parcial del archivo "+f.subtotal;
    }
    lote.append(fila);
    nuevo.Detalles.push({
      id:fila.id,cargos:[],materiales:[],equipos:[],transportes:[],viaticos:[],seguros:[],
      proveedores:[],otros:[{item:1,descripcion:"Precio unitario "+f.item,precio:f.precio}]
    });
  });
  tabla.append(lote);
  nuevo.ActualizarDetalle();
  const modelo=nuevo.ObtenerModelo();
  if (modelo.detalles.length!==filas.length || modelo.otros.length!==filas.length ||
      (cliente && String(cliente.id)!==String(modelo.clienteId)) ||
      (area && String(area.id)!==String(modelo.areaId)))
    throw Error("El ERP armó un modelo diferente del esperado.");
  let distintos=0;
  filas.forEach((f,i)=>{
    const d=modelo.detalles[i],o=modelo.otros[i];
    if (o.orden!==i || d.orden!==i || d.codigo!==f.codigo || d.agrupador!==f.agrupador ||
        d.descripcion!==f.descripcion.replace(/\r\n?/g,"\n") || d.unidadMedida!==f.um ||
        d.cantidad!==f.cantidad || o.precio!==f.precio || Number(tabla.rows[i].cells[7].innerText)!==Number(Number(f.precio).toFixed(2)))
      throw Error("No se pudo verificar la partida "+(i+1));
    if(Number(tabla.rows[i].cells[9].innerText)!==Number(f.subtotal)) distintos++;
  });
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
  document.title="Revisión sin guardar | "+(cab.codigo||"Cotización");
  return {filas:modelo.detalles.length,costos:modelo.otros.length,distintos,base,total,avisos,
          area:buscar("Area").value, cliente:buscar("Cliente").value,pago:buscar("CondicionPago").selectedIndex};
}
