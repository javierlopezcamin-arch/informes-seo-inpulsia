#!/usr/bin/env python3
"""
Etiquetas de Google Analytics en español para el informe del cliente.
Solo se traduce al mostrar: los datos y los filtros siguen con el nombre original de GA4.
Lo que no esté en las tablas sale tal como lo da Google.
"""

CHANNELS = {
    "Organic Search": "Búsqueda orgánica", "Direct": "Directo", "Organic Social": "Redes sociales",
    "Referral": "Enlaces de otras webs", "AI Assistant": "Asistentes de IA", "Unassigned": "Sin asignar",
    "Paid Search": "Anuncios en buscadores", "Paid Social": "Anuncios en redes sociales",
    "Paid Shopping": "Anuncios de Shopping", "Paid Video": "Anuncios en vídeo", "Paid Other": "Otros anuncios",
    "Display": "Anuncios de display", "Cross-network": "Anuncios multirred", "Email": "Correo electrónico",
    "Organic Shopping": "Shopping orgánico", "Organic Video": "Vídeo orgánico", "Affiliates": "Afiliados",
    "Audio": "Audio", "SMS": "SMS", "Mobile Push Notifications": "Notificaciones móviles",
}

DEVICES = {"desktop": "ordenador", "mobile": "móvil", "tablet": "tablet", "smart tv": "televisor"}

# Nombres del estándar Unicode CLDR, el mismo que usa Google
COUNTRIES = {
    "(not set)": "Sin identificar",
    "Afghanistan": "Afganistán", "Algeria": "Argelia", "American Samoa": "Samoa Americana", "Anguilla": "Anguila",
    "Antarctica": "Antártida", "Antigua & Barbuda": "Antigua y Barbuda", "Ascension Island": "Isla de la Ascensión",
    "Azerbaijan": "Azerbaiyán", "Bahrain": "Baréin", "Bangladesh": "Bangladés", "Belarus": "Bielorrusia",
    "Belgium": "Bélgica", "Belize": "Belice", "Benin": "Benín", "Bermuda": "Bermudas", "Bhutan": "Bután",
    "Bosnia & Herzegovina": "Bosnia y Herzegovina", "Botswana": "Botsuana", "Bouvet Island": "Isla Bouvet",
    "Brazil": "Brasil", "British Indian Ocean Territory": "Territorio Británico del Océano Índico",
    "British Virgin Islands": "Islas Vírgenes Británicas", "Brunei": "Brunéi", "Cambodia": "Camboya",
    "Cameroon": "Camerún", "Canada": "Canadá", "Canary Islands": "Canarias", "Cape Verde": "Cabo Verde",
    "Caribbean Netherlands": "Caribe neerlandés", "Cayman Islands": "Islas Caimán",
    "Central African Republic": "República Centroafricana", "Ceuta & Melilla": "Ceuta y Melilla",
    "Christmas Island": "Isla de Navidad", "Clipperton Island": "Isla Clipperton",
    "Cocos (Keeling) Islands": "Islas Cocos", "Comoros": "Comoras", "Congo - Brazzaville": "Congo",
    "Congo - Kinshasa": "República Democrática del Congo", "Cook Islands": "Islas Cook", "Croatia": "Croacia",
    "Curaçao": "Curazao", "Cyprus": "Chipre", "Czechia": "Chequia", "Côte d'Ivoire": "Côte d’Ivoire",
    "Denmark": "Dinamarca", "Diego Garcia": "Diego García", "Djibouti": "Yibuti",
    "Dominican Republic": "República Dominicana", "Egypt": "Egipto", "Equatorial Guinea": "Guinea Ecuatorial",
    "Eswatini": "Esuatini", "Ethiopia": "Etiopía", "Falkland Islands": "Islas Malvinas",
    "Faroe Islands": "Islas Feroe", "Fiji": "Fiyi", "Finland": "Finlandia", "France": "Francia",
    "French Guiana": "Guayana Francesa", "French Polynesia": "Polinesia Francesa",
    "French Southern Territories": "Territorios Australes Franceses", "Gabon": "Gabón", "Germany": "Alemania",
    "Greece": "Grecia", "Greenland": "Groenlandia", "Grenada": "Granada", "Guadeloupe": "Guadalupe",
    "Guernsey": "Guernesey", "Guinea-Bissau": "Guinea-Bisáu", "Haiti": "Haití",
    "Heard & McDonald Islands": "Islas Heard y McDonald", "Hong Kong SAR China": "RAE de Hong Kong (China)",
    "Hungary": "Hungría", "Iceland": "Islandia", "Iran": "Irán", "Iraq": "Irak", "Ireland": "Irlanda",
    "Isle of Man": "Isla de Man", "Italy": "Italia", "Japan": "Japón", "Jordan": "Jordania",
    "Kazakhstan": "Kazajistán", "Kenya": "Kenia", "Kyrgyzstan": "Kirguistán", "Latvia": "Letonia",
    "Lebanon": "Líbano", "Lesotho": "Lesoto", "Libya": "Libia", "Lithuania": "Lituania", "Luxembourg": "Luxemburgo",
    "Macao SAR China": "RAE de Macao (China)", "Malawi": "Malaui", "Malaysia": "Malasia", "Maldives": "Maldivas",
    "Marshall Islands": "Islas Marshall", "Martinique": "Martinica", "Mauritius": "Mauricio", "Mexico": "México",
    "Moldova": "Moldavia", "Monaco": "Mónaco", "Morocco": "Marruecos", "Myanmar (Burma)": "Myanmar (Birmania)",
    "Netherlands": "Países Bajos", "New Caledonia": "Nueva Caledonia", "New Zealand": "Nueva Zelanda",
    "Niger": "Níger", "Norfolk Island": "Isla Norfolk", "North Korea": "Corea del Norte",
    "North Macedonia": "Macedonia del Norte", "Northern Mariana Islands": "Islas Marianas del Norte",
    "Norway": "Noruega", "Oman": "Omán", "Pakistan": "Pakistán", "Palau": "Palaos",
    "Palestinian Territories": "Territorios Palestinos", "Panama": "Panamá",
    "Papua New Guinea": "Papúa Nueva Guinea", "Peru": "Perú", "Philippines": "Filipinas",
    "Pitcairn Islands": "Islas Pitcairn", "Poland": "Polonia", "Qatar": "Catar", "Romania": "Rumanía",
    "Russia": "Rusia", "Rwanda": "Ruanda", "Réunion": "Reunión", "Saudi Arabia": "Arabia Saudí",
    "Sierra Leone": "Sierra Leona", "Singapore": "Singapur", "Slovakia": "Eslovaquia", "Slovenia": "Eslovenia",
    "Solomon Islands": "Islas Salomón", "South Africa": "Sudáfrica",
    "South Georgia & South Sandwich Islands": "Islas Georgia del Sur y Sandwich del Sur",
    "South Korea": "Corea del Sur", "South Sudan": "Sudán del Sur", "Spain": "España",
    "St. Barthélemy": "San Bartolomé", "St. Helena": "Santa Elena", "St. Kitts & Nevis": "San Cristóbal y Nieves",
    "St. Lucia": "Santa Lucía", "St. Martin": "San Martín", "St. Pierre & Miquelon": "San Pedro y Miquelón",
    "St. Vincent & Grenadines": "San Vicente y las Granadinas", "Sudan": "Sudán", "Suriname": "Surinam",
    "Svalbard & Jan Mayen": "Svalbard y Jan Mayen", "Sweden": "Suecia", "Switzerland": "Suiza", "Syria": "Siria",
    "São Tomé & Príncipe": "Santo Tomé y Príncipe", "Taiwan": "Taiwán", "Tajikistan": "Tayikistán",
    "Thailand": "Tailandia", "Trinidad & Tobago": "Trinidad y Tobago", "Tristan da Cunha": "Tristán de Acuña",
    "Tunisia": "Túnez", "Turkmenistan": "Turkmenistán", "Turks & Caicos Islands": "Islas Turcas y Caicos",
    "Türkiye": "Turquía", "U.S. Outlying Islands": "Islas menores alejadas de EE. UU.",
    "U.S. Virgin Islands": "Islas Vírgenes de EE. UU.", "Ukraine": "Ucrania",
    "United Arab Emirates": "Emiratos Árabes Unidos", "United Kingdom": "Reino Unido",
    "United States": "Estados Unidos", "Uzbekistan": "Uzbekistán", "Vatican City": "Ciudad del Vaticano",
    "Wallis & Futuna": "Wallis y Futuna", "Western Sahara": "Sáhara Occidental", "Zimbabwe": "Zimbabue",
    "Åland Islands": "Islas Aland",
}


def channel_es(name: str) -> str:
    return CHANNELS.get(name, name)


def device_es(name: str) -> str:
    return DEVICES.get(str(name).lower(), name)


def country_es(name: str) -> str:
    return COUNTRIES.get(str(name).replace("’", "'"), name)
