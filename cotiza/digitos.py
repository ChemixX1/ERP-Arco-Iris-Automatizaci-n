"""Reconocimiento sin red de los dos tipos de letra de la planilla comercial.

Cada prototipo contiene 10 filas de siete píxeles de un dígito. Se rechazan
fuentes desconocidas, símbolos faltantes y residuos a la izquierda del número.
"""
import numpy as np
from decimal import Decimal


_FUENTES = (
    ("7848ccccc4c4cccc4878","1030501010101010107c","78cccc0c0c183060c0fc",
     "784ccc0c380c0484cc78","18183828484888fc0808","784040784c040484cc78",
     "384cc080f8cc84c44c38","fc040c08181010302020","784cc44c78cc8484cc78",
     "78cc8484cc74040cc878"),
    ("386c4444444444446c38","08187808080808080808","384444040c18306040fc",
     "3844040c180404044478","08181828684888fc0808","3c206040784404044478",
     "3c644040786444446438","7e040818101030302020","384c4444386c44446c38",
     "386c44444c3c04044c38"),
)
MODELOS = tuple([int(x,16) for x in fuente] for fuente in _FUENTES)


def glifo(a, fuente):
    muestra = int.from_bytes(np.packbits(a,axis=1).tobytes(), 'big')
    distancias = [(muestra ^ patron).bit_count() for patron in MODELOS[fuente]]
    d = min(distancias)
    if d > 3 or distancias.count(d)>1:
        raise ValueError("grafía numérica desconocida")
    return str(distancias.index(d))


def numero(im, columna):
    tinta = np.asarray(im.convert('L')) < 165
    if tinta.shape[1] != (80,89,108)[columna]:
        raise ValueError("ancho de columna no reconocido")
    if tinta[:3].mean(1).max() > .4:
        tinta[:3] = False
    if tinta[-1].mean() > .4:
        tinta[-2:] = False
    inicio = [0,20,29][columna]
    y = np.where(tinta[:,inicio:])[0]
    if not y.size or (len(y)<5 and y.max()<3):
        return None
    if not 10 <= int(y.max()-y.min()+1) <= 12:
        raise ValueError("altura numérica no reconocida")
    banda = tinta[y.min():y.min()+10]
    fin = (78,82,107)[columna]
    cifras = []
    while fin-7>=inicio:
        if len(cifras)==2 or (columna and len(cifras)>2 and (len(cifras)-2)%3==0):
            if len(cifras)>2 and not banda[:,inicio:fin].any():
                break
            if not banda[8:,fin-4:fin].any():
                raise ValueError("falta el separador decimal o de millares")
            fin-=4
        seccion = banda[:,fin-7:fin]
        if not seccion.any():
            break
        cifras.append(glifo(seccion,int(columna==2)))
        fin-=7
    if len(cifras)<3 or banda[:,inicio:fin].any():
        raise ValueError("número incompleto")
    return Decimal(''.join(reversed(cifras)))/100
