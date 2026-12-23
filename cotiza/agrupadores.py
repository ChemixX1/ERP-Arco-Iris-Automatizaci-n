"""Construye agrupadores por la jerarquía del presupuesto, sin alterar sus partidas."""
import re


def ruta(item):
    """2.03.00 → (2, 3). También reconoce 04.06.02.00 y ceros iniciales."""
    s = str(item or "").strip().rstrip(".")
    if not re.fullmatch(r"\d+(?:\.\d+)*", s):
        return ()
    numeros = [int(n) for n in s.split(".")]
    while len(numeros) > 1 and numeros[-1] == 0:
        numeros.pop()
    return tuple(numeros)


def subordinado(hijo, padre):
    return bool(padre and len(hijo)>len(padre) and hijo[:len(padre)]==padre)


class Agrupadores:
    def __init__(self):
        self.niveles = []

    @property
    def nombre(self):
        return " - ".join(titulo for _,titulo,_ in self.niveles)

    def titulo(self, item, descripcion, *, capitulo=False):
        """El capítulo sin puntos (como «2 ESTRUCTURAS») es un grupo simple.

        Un título jerárquico posterior lo sustituye. Los títulos con varios
        componentes conservan todos sus ancestros, incluso al cambiar de página.
        """
        clave=ruta(item)
        texto=" ".join(descripcion.split())
        while self.niveles:
            padre, _, compuesto = self.niveles[-1]
            if compuesto and subordinado(clave,padre):
                break
            self.niveles.pop()
        self.niveles.append((clave,texto,capitulo or "." in str(item)))

    def partida(self, item, descripcion, siguiente="", explicito=""):
        if explicito:
            self.titulo("", explicito)
            return explicito
        # Un renglón con cantidad y precio también puede abrir un desglose
        # (07.05.00 seguido de 07.05.01). Se factura una sola vez.
        if re.search(r"\.0+$",str(item)) and subordinado(ruta(siguiente),ruta(item)):
            self.titulo(item,descripcion)
        return self.nombre

