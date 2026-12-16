"""Casos de uso del catálogo."""

from sigat_api.compartido.errores import Conflicto, NoEncontrado, ReglaNegocio
from sigat_api.compartido.tipos import Actor
from sigat_api.infra.cola.cola import TAREA_GENERAR_PAQUETE, Cola
from sigat_api.modules.catalogo import esquemas as e
from sigat_api.modules.catalogo.dominio import CATALOGOS, POR_CODIGO, DefinicionCatalogo
from sigat_api.modules.catalogo.repositorio import RepositorioCatalogo


class ServicioCatalogo:
    def __init__(self, repo: RepositorioCatalogo, cola: Cola) -> None:
        self._repo = repo
        self._cola = cola

    @staticmethod
    def _info(cat: DefinicionCatalogo, items: list[e.ItemCatalogo]) -> e.CatalogoInfo:
        nombres = ", ".join(i.descripcion for i in items[:4]) + ("…" if len(items) > 4 else "")
        return e.CatalogoInfo(
            codigo=cat.codigo,
            titulo=cat.titulo,
            editable=cat.editable,
            total_items=len(items),
            resumen=f"{len(items)} valores: {nombres}" if items else "Sin valores",
        )

    async def listar(self, actor: Actor) -> list[e.CatalogoInfo]:
        tarjetas = []
        for cat in CATALOGOS:
            items = await self.items(actor, cat.codigo, incluir_inactivos=False)
            tarjetas.append(self._info(cat, items))
        return tarjetas

    async def items(self, actor: Actor, codigo: str, incluir_inactivos: bool) -> list[e.ItemCatalogo]:
        """404 si ``codigo`` no está en ``dominio.POR_CODIGO``. Columnas: ``<prefijo>_id``,
        ``<prefijo>_descripcion``, ``<prefijo>_codigo`` (si existe), la de activo y el resto en atributos."""
        cat = POR_CODIGO.get(codigo)
        if cat is None:
            raise NoEncontrado("Ese catálogo no existe.", codigo="CATALOGO_NO_ENCONTRADO")
        resultado = []
        for fila in await self._repo.items(cat, incluir_inactivos):
            # El texto visible está en _descripcion en casi todos; en algunos en _nombre o _titulo.
            col_texto = next(
                (
                    f"{cat.prefijo}_{c}"
                    for c in ("descripcion", "nombre", "titulo")
                    if f"{cat.prefijo}_{c}" in fila
                ),
                f"{cat.prefijo}_descripcion",
            )
            fijas = {f"{cat.prefijo}_id", col_texto, f"{cat.prefijo}_codigo", cat.columna_activo}
            resultado.append(
                e.ItemCatalogo(
                    id=int(fila[f"{cat.prefijo}_id"]),
                    descripcion=str(fila.get(col_texto) or ""),
                    codigo=fila.get(f"{cat.prefijo}_codigo"),
                    activo=bool(fila[cat.columna_activo]) if cat.columna_activo else True,
                    atributos={k: _json(v) for k, v in fila.items() if k not in fijas},
                )
            )
        return resultado

    async def reemplazar(self, actor: Actor, codigo: str, s: e.ReemplazoCatalogo) -> e.CatalogoInfo:
        """Reglas (web): sin repetidos (sin distinguir mayúsculas), al menos un valor.
        Ausente y en uso -> se retira (activo=false); si el catálogo no admite retiro
        y el valor está en uso -> 409 ``VALOR_EN_USO``. Invalida los paquetes de campo
        (tarea ``generar_paquete_campo``) porque el móvil trae los catálogos precargados."""
        cat = POR_CODIGO.get(codigo)
        if cat is None:
            raise NoEncontrado("Ese catálogo no existe.", codigo="CATALOGO_NO_ENCONTRADO")
        if not cat.editable:
            raise ReglaNegocio("Este catálogo es de solo lectura.", codigo="CATALOGO_SOLO_LECTURA")
        descripciones = [item.descripcion.strip() for item in s.items]
        if any(not d for d in descripciones):
            raise ReglaNegocio("Los valores no pueden estar vacíos.", codigo="VALOR_VACIO")
        normalizadas = [d.casefold() for d in descripciones]
        if len(set(normalizadas)) != len(normalizadas):
            raise ReglaNegocio("No se permiten valores repetidos en el catálogo.", codigo="VALOR_DUPLICADO")

        existentes = await self._repo.items(cat, incluir_inactivos=True)
        id_col = f"{cat.prefijo}_id"
        col_texto = (
            next(
                (
                    f"{cat.prefijo}_{sufijo}"
                    for sufijo in ("descripcion", "nombre", "titulo")
                    if f"{cat.prefijo}_{sufijo}" in existentes[0]
                ),
                f"{cat.prefijo}_descripcion",
            )
            if existentes
            else f"{cat.prefijo}_descripcion"
        )
        por_id = {int(f[id_col]): f for f in existentes}
        por_desc = {str(f.get(col_texto) or "").strip().casefold(): int(f[id_col]) for f in existentes}

        resueltos: list[dict[str, object]] = []
        conservados: set[int] = set()
        for item, descripcion, normalizada in zip(s.items, descripciones, normalizadas, strict=True):
            if item.id is not None:
                if item.id not in por_id:
                    raise ReglaNegocio(
                        "El valor indicado ya no existe en el catálogo.", codigo="VALOR_NO_ENCONTRADO"
                    )
                fila_id: int | None = item.id
            else:
                fila_id = por_desc.get(normalizada)
            if fila_id is not None:
                conservados.add(fila_id)
            resueltos.append(
                {
                    "id": fila_id,
                    "descripcion": descripcion,
                    "codigo": item.codigo,
                    "activo": item.activo,
                    "atributos": item.atributos,
                }
            )

        for fila_id, fila in por_id.items():
            if fila_id in conservados:
                continue
            if cat.columna_activo:
                await self._repo.retirar(cat, fila_id)
                continue
            if await self._repo.en_uso(cat, fila_id):
                nombre = str(fila.get(col_texto) or fila_id)
                raise Conflicto(
                    f"El valor «{nombre}» está en uso y no se puede retirar.", codigo="VALOR_EN_USO"
                )
            await self._repo.retirar(cat, fila_id)

        await self._repo.guardar(cat, resueltos)
        motivo = f"Actualización del catálogo {cat.codigo} ({cat.titulo})"
        for pred_id in await self._repo.invalidar_paquetes(motivo):
            await self._cola.encolar(
                TAREA_GENERAR_PAQUETE,
                {"pred_id": pred_id, "motivo": motivo},
                clave_unica=f"paquete:{pred_id}",
            )
        return self._info(cat, await self.items(actor, codigo, incluir_inactivos=False))

    async def departamentos(self) -> list[e.Departamento]:
        return [e.Departamento(**f) for f in await self._repo.departamentos()]

    async def municipios(self, depa_id: int | None) -> list[e.Municipio]:
        return [e.Municipio(**f) for f in await self._repo.municipios(depa_id)]


def _json(valor: object) -> object:
    """Valores aptos para JSON (números con decimales y fechas como texto)."""
    if valor is None or isinstance(valor, bool | int | float | str):
        return valor
    return str(valor)
