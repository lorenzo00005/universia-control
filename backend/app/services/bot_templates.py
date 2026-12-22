"""Textos del bot. Ninguno confirma un pago: eso lo hace siempre una persona al marcar la venta."""

SALUDO = "saludo"
ALIAS = "alias"
REVISAR = "revisar"
NO_ENTENDI = "no_entendi"
LISTO = "listo"
FAQ = "faq"  # sin plantilla: sale la respuesta guardada, tal cual

TEMPLATES: dict[str, list[str]] = {
    SALUDO: [
        "Hola! Cómo va?",
        "Holaa, todo bien?",
        "Buenas! Cómo andás?",
        "Hola, qué tal?",
        "Hola! Gracias por escribir",
    ],
    ALIAS: [
        "Te paso el alias: {alias}",
        "El alias es {alias}",
        "Anotá el alias: {alias}",
        "{alias} ese es el alias. Cuando transfieras mandame el comprobante",
        "Este es el alias: {alias}, avisame cuando transfieras",
    ],
    REVISAR: [
        "Dale, ya lo reviso",
        "Bien, dame un ratito que lo reviso",
        "Ahí lo miro y te aviso",
        "Ok, lo reviso y te digo",
        "Dale, aguantame que lo chequeo",
    ],
    NO_ENTENDI: [
        "Perdón, no te entendí. Me lo decís de otra forma?",
        "Uh, no te entendí bien. Qué necesitás?",
        "No me quedó claro, me explicás de nuevo?",
        "Disculpá, no entendí. Necesitás el alias?",
    ],
    LISTO: [
        "Listo! Gracias",
        "Ya está listo, gracias!",
        "Listoo, cualquier cosa me escribís",
        "Listo, ya quedó. Gracias!",
    ],
}
