"""Frases iniciales por intención. Se siembran una sola vez en la tabla bot_phrases; después se editan en el panel."""

PIDE_ALIAS = """
alias; alis; alia; el alias; tu alias; un alias; ali as; me pasas el alias; pasame el alias; me das el alias; mandame el alias
cual es el alias; cual es tu alias; que alias; tenes alias; alias para transferir; alias para cargar; alias de hoy; alias actual
sigue el mismo alias; es el mismo alias; cambio el alias; me repetis el alias
cbu; cvu; sbu; cbu o alias; alias o cbu; alias o cvu; numero de cbu; numero de cvu; clave bancaria
cuenta; cta; numero de cuenta; nro de cuenta; que cuenta; cual es la cuenta; me pasas la cuenta; pasame la cuenta; me das la cuenta
dame la cuenta; mandame la cuenta; necesito la cuenta; tenes cuenta; cuenta para transferir; cuenta para depositar; cuenta para pagar
cuenta bancaria; cuenta de mercado pago; cuenta dni; que cuenta transfiero; que cuenta deposito; que cuenta mando; que cuenta te paso
datos; los datos; datos para transferir; datos para depositar; datos para pagar; datos para cargar; datos para la transferencia
datos bancarios; datos de la cuenta; datos de cuenta; datos de transferencia; datos de pago; me pasas los datos; pasame los datos
me das los datos; dame los datos; mandame los datos; necesito los datos; me mandas los datos; medio de pago; medios de pago
pasame; pasamelo; pasa; pasas; pasan; me pasas; me pasan; me pasarias; me lo pasas; podes pasarme; pasarme; mandame; mandamelo
mandas; me mandas; me lo mandas; me envias; enviame; dame; damelo; das; me das; me darias; me lo das; me tiras; tirame
donde transfiero; adonde transfiero; a donde transfiero; donde deposito; adonde deposito; a donde deposito; donde pago; adonde pago; a donde pago
donde transferir; donde depositar; donde pagar; donde cargar; donde puedo transferir; donde mando; adonde mando; a donde mando
donde envio; donde giro; donde mando la plata; donde cargo; donde abono; donde hago la transferencia; donde hago el deposito; donde hay que transferir
a quien transfiero; a quien le transfiero; a quien deposito; a quien le pago; a que transfiero
como pago; como te pago; como transfiero; como deposito; como cargo; como abono; como hago para pagar; como hago para transferir
como hago para cargar; como hago para depositar; como puedo pagar; como puedo cargar; como puedo transferir; como puedo depositar
como se paga; como se carga; como es para pagar; como es para cargar; como es para transferir; como pagar; como cargar; como transferir; como depositar
quiero cargar; quiero depositar; quiero transferir; quiero pagar; quiero abonar; quiero hacer una carga; quiero hacer un deposito
quiero hacer una transferencia; quiero cargar saldo; quiero cargar fichas; quisiera cargar; quisiera transferir; quisiera depositar; quisiera pagar
queria cargar; queria transferir; queria depositar; queria pagar; necesito cargar; necesito transferir; necesito depositar; necesito pagar
voy a cargar; voy a transferir; voy a depositar; voy a pagar; puedo cargar; puedo transferir; puedo depositar; puedo pagar; te quiero transferir; te quiero pagar
para cargar; para transferir; para depositar; para pagar; cargar; transferir; depositar; pagar; una carga; cargame
mercado pago; mercadopago; mp; por mp; el mp; tenes mp; pasame el mp; me pasas el mp; pago por mp; te pago por mp
pasamelo de nuevo; me lo pasas de nuevo; mandamelo de nuevo; mandamelo otra vez; me lo repetis; repetimelo
"""

COMPROBANTE = """
ya pague; ya transferi; ya deposite; ya te transferi; ya te pague; ya esta pago; ya lo pague; ya hice la transferencia; ya mande la plata
te transferi; te deposite; te pague; transferi recien; acabo de transferir; acabo de pagar; acabo de depositar; hice la transferencia; hice el deposito
listo transferi; listo pague; ahi transferi; ahi te transferi; ahi te mande; ahi va el comprobante; ahi te mando el comprobante
te mando el comprobante; te paso el comprobante; comprobante; el comprobante; comprobante de pago; comprobante de transferencia; recibo de pago; transferencia realizada
"""

SALUDO = """
hola; ola; holi; holis; hey; ey; hello; buenas; buenos dias; buen dia; buenas tardes; buenas noches; buenas buenas; saludos
hola como estas; como estas; como andas; como va; como esta; como andan; que tal; todo bien; que haces; hola que tal; hola buenas
"""

AGRADECIMIENTO = """
gracias; muchas gracias; mil gracias; gracias totales; grax; ok; oka; okey; okis; dale; dale gracias; listo; listo gracias; genial; perfecto; barbaro
buenisimo; joya; excelente; de acuerdo; entendido; de una; de diez; bien; bueno; si; no; no gracias; nada; de nada; igualmente; un abrazo; recibido
ahi va; jaja; jeje; ah; sos un genio; buen finde
"""

RECLAMO = """
quiero hacer un reclamo; me estafaron; es una estafa; me robaron; quiero mi plata; devolveme la plata; quiero que me devuelvan la plata; no me cargaron
no me acreditaron; hace rato que espero; me bloquearon; quiero hablar con alguien; quiero hablar con una persona; pasame con una persona
"""


def _split(block: str) -> list[str]:
    return [phrase.strip() for line in block.splitlines() for phrase in line.split(";") if phrase.strip()]


SEED: dict[str, list[str]] = {
    "pide_alias": _split(PIDE_ALIAS),
    "comprobante": _split(COMPROBANTE),
    "saludo": _split(SALUDO),
    "agradecimiento": _split(AGRADECIMIENTO),
    "reclamo": _split(RECLAMO),
}
