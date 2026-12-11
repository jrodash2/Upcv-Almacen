document.addEventListener('DOMContentLoaded', function () {
    const formulario = document.getElementById('exportar-lineas-kardex');
    const tabla = document.getElementById('tabla-historial-kardex');
    const marcarPagina = document.getElementById('seleccionar-pagina-kardex');
    const limpiar = document.getElementById('limpiar-lineas-kardex');
    const contador = document.getElementById('total-lineas-kardex');
    const botones = formulario.querySelectorAll('[data-exportar-lineas]');
    const selector = 'input[type="checkbox"][name="lineas"]';
    const $ = window.jQuery;

    function casillasTodas() {
        if ($ && $.fn.DataTable && $.fn.DataTable.isDataTable(tabla)) {
            return $(tabla).DataTable().rows().nodes().toArray()
                .map(fila => fila.querySelector(selector)).filter(Boolean);
        }
        return Array.from(tabla.querySelectorAll(selector));
    }

    function actualizar() {
        const visibles = Array.from(tabla.querySelectorAll(selector));
        const marcadas = visibles.filter(casilla => casilla.checked).length;
        const total = casillasTodas().filter(casilla => casilla.checked).length;
        marcarPagina.checked = visibles.length > 0 && marcadas === visibles.length;
        marcarPagina.indeterminate = marcadas > 0 && marcadas < visibles.length;
        marcarPagina.disabled = visibles.length === 0;
        limpiar.disabled = total === 0;
        botones.forEach(boton => { boton.disabled = total === 0; });
        contador.textContent = total + (total === 1 ? ' línea seleccionada' : ' líneas seleccionadas');
    }

    formulario.addEventListener('change', function (evento) {
        if (evento.target === marcarPagina) {
            tabla.querySelectorAll(selector).forEach(casilla => { casilla.checked = marcarPagina.checked; });
        }
        actualizar();
    });

    limpiar.addEventListener('click', function () {
        casillasTodas().forEach(casilla => { casilla.checked = false; });
        actualizar();
    });

    formulario.addEventListener('submit', function (evento) {
        formulario.querySelectorAll('[data-linea-adicional]').forEach(campo => campo.remove());
        const activas = casillasTodas().filter(casilla => casilla.checked);
        if (!activas.length) {
            evento.preventDefault();
            return;
        }
        activas.filter(casilla => casilla.form !== formulario).forEach(casilla => {
            const campo = document.createElement('input');
            campo.type = 'hidden';
            campo.name = 'lineas';
            campo.value = casilla.value;
            campo.dataset.lineaAdicional = '';
            formulario.appendChild(campo);
        });
    });

    if ($) $(tabla).on('draw.dt', actualizar);
    marcarPagina.hidden = false;
    limpiar.hidden = false;
    actualizar();
});
