datos => {
  "use strict";
  const { ruta, cab, filas, cliente, area, id, ruc } = datos;
  const campo = nombre => {
    const el = document.getElementById(nombre);
    if (!el) throw Error("Falta el campo ERP " + nombre);
    return el;
  };
  const tabla = campo("tblDetalle").tBodies[0];
  const anterior = nuevo.ObtenerModelo();
  const inicio = anterior.detalles.length;
  const texto = s => String(s ?? "").replace(/\s+/g, " ").trim();
  if (location.pathname !== ruta || String(anterior.id ?? "") !== id ||
      !Array.isArray(nuevo.Detalles) || tabla.rows.length !== inicio ||
      anterior.estado !== "EMITIDO" || (!id && inicio) || campo("btnGuardar").disabled)
    throw Error("El formulario de destino no está disponible para editar.");
  if (id) {
    if (campo("Cliente").value.split("/")[0].trim() !== ruc ||
        ![...document.querySelectorAll("input")].some(el => el.value === cab.codigo))
      throw Error("El destino no corresponde al código y cliente verificados.");
    const clave = valor => texto(valor).toUpperCase();
    // Solo extender una secuencia ya verificada. Nunca sustituir presupuestos o desgloses.
    for (const [i, d] of anterior.detalles.entries()) {
      const f = filas[i];
      const otros = anterior.otros.filter(o => Number(o.orden) === i);
      if (!f || clave(d.descripcion) !== clave(f.descripcion) ||
          clave(d.agrupador) !== clave(f.agrupador) || clave(d.codigo) !== clave(f.codigo) ||
          clave(d.unidadMedida) !== clave(f.um) || Number(d.cantidad) !== Number(f.cantidad) ||
          otros.length !== 1 || Number(otros[0].precio) !== Number(f.precio))
        throw Error("La partida existente " + (i+1) + " no coincide. Se conserva la ficha.");
    }
    if (inicio === filas.length) return { existentes: inicio, agregadas: 0 };
  } else {
    if (cliente) SetCliente(cliente);
    if (area) SetArea(area);
    for (const [key, value] of Object.entries({
      Fecha:cab.fecha, FechaInicio:cab.fecha_inicio, FechaFin:cab.fecha_fin,
      Validez:cab.validez, TiempoEntrega:cab.entrega, TiempoGarantia:cab.garantia_meses,
      Solicitante:cab.solicitante, AreaSolicitante:cab.area_solicitante,
      CompradorResponsable:cab.comprador, NroSolicitudPedido:cab.pedido,
      NroPeticionOferta:cab.oferta, Descripcion:cab.descripcion, Garantia:cab.garantia,
      Observacion:cab.observacion, Descuento:cab.descuento, CostoIndirecto:cab.gastos, Utilidad:cab.utilidad
    })) {
      if (value == null || value === "") continue;
      campo(key).value = String(value);
      if (texto(campo(key).value) !== texto(value)) throw Error("Verifica " + key);
    }
    function elegir(key, value) {
      if (!value) return;
      const select = campo(key);
      const opt = [...select.options].find(o => texto(o.text).toUpperCase() === texto(value).toUpperCase());
      select.selectedIndex = opt?.index ?? -1;
      if (!opt && key === "TipoCambio") throw Error("Verifica la moneda en el ERP.");
    }
    elegir("SedeId", cab.sede);
    elegir("TipoDocumento", cab.tipo_documento || (/factura/i.test(cab.pago||"") ? "FACTURA" : ""));
    const dias = (cab.pago||"").match(/(\d+)\s*d[ií]as/i);
    elegir("CondicionPago", dias ? "CREDITO_"+dias[1]+"_DIAS" : cab.pago);
    elegir("TipoCambio", cab.moneda);
    $("#TipoCambio").trigger("change");
    if (cab.moneda === "DOLARES_AMERICANOS") campo("ValorCambio").value = cab.valor_cambio;
  }
  $("#btnNuevoDetalle").trigger("click");
  if (tabla.rows.length !== inicio+1 || nuevo.Detalles.length !== inicio)
    throw Error("Cambió el formulario de partidas del ERP.");
  const plantilla = tabla.rows[inicio];
  plantilla.remove();
  const fragmento = document.createDocumentFragment();
  for (let i = inicio; i < filas.length; i++) {
    const f = filas[i];
    const fila = plantilla.cloneNode(true);
    fila.id = "_carga_" + i;
    fila.dataset.precio = f.precio;
    for (const [key, value] of Object.entries({ codigo:f.codigo, agrupador:f.agrupador,
      descripcion:f.descripcion, cantidad:f.cantidad, unidadmedida:f.um }))
      fila.querySelector("." + key).value = value || "";
    fragmento.append(fila);
    const detalle = { id:fila.id, cargos:[], materiales:[], equipos:[], transportes:[], viaticos:[],
      seguros:[], proveedores:[], otros:[{item:1, descripcion:texto(f.descripcion), precio:f.precio}] };
    nuevo.Detalles.push(detalle);
    // El ERP inserta las descripciones de Otros en un atributo HTML al seleccionar la fila.
    $(fila).find("span.seleccionar").on("click", () => {
      const original = detalle.otros;
      const seguro = original.map(o => ({...o, descripcion:String(o.descripcion)
        .replace(/&/g,"&amp;").replace(/"/g,"&quot;").replace(/</g,"&lt;").replace(/>/g,"&gt;")}));
      detalle.otros = seguro;
      const restaurar = () => { if (detalle.otros === seguro) detalle.otros = original; };
      $(tabla).one("click", restaurar);
      setTimeout(restaurar, 0);
    });
  }
  tabla.append(fragmento);
  nuevo.ActualizarDetalle();
  const final = nuevo.ObtenerModelo();
  if (final.detalles.length !== filas.length || final.otros.length !== filas.length ||
      (cliente && String(final.clienteId) !== String(cliente.id)) ||
      (area && String(final.areaId) !== String(area.id)) ||
      (!id && cab.moneda === "DOLARES_AMERICANOS" &&
        (String(final.tipoCambio) !== "1" || Number(final.valorCambio) !== Number(cab.valor_cambio))))
    throw Error("El ERP interpretó datos diferentes.");
  if (id) {
    for (const [key, value] of Object.entries(anterior)) {
      const actual = Array.isArray(value) ? final[key].slice(0,value.length) : final[key];
      if (JSON.stringify(actual) !== JSON.stringify(value))
        throw Error("El ERP modificó un dato previo. Se canceló la carga.");
    }
  }
  for (let i = inicio; i < filas.length; i++) {
    const f=filas[i], d=final.detalles[i], o=final.otros[i];
    if (d.orden !== i || o.orden !== i || d.codigo !== f.codigo ||
        texto(d.agrupador) !== texto(f.agrupador) || texto(d.descripcion) !== texto(f.descripcion) ||
        d.unidadMedida !== f.um || Number(d.cantidad) !== Number(f.cantidad) ||
        Number(o.precio) !== Number(f.precio) || o.descripcion !== texto(f.descripcion))
      throw Error("No se pudo verificar la partida " + (i+1));
  }
  return { existentes: inicio, agregadas: filas.length - inicio };
}
