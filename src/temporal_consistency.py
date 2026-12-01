from datetime import datetime
from zoneinfo import ZoneInfo


class TemporalConsistencyPass:
    def __init__(
        self,
        timezone_name: str = "Europe/Oslo",
    ):
        self.timezone_name = timezone_name

    def current_date(self) -> str:
        return (
            datetime.now(
                ZoneInfo(self.timezone_name)
            )
            .date()
            .isoformat()
        )

    def build_messages(
        self,
        draft: str,
        source_context: str,
    ) -> list[dict[str, str]]:
        current_date = self.current_date()

        return [
            {
                "role": "system",
                "content": (
                    "Du er en kontrollør for tidsmessig "
                    "konsistens.\n"
                    f"Dagens dato i Europe/Oslo er "
                    f"{current_date}.\n\n"
                    "Kontroller utkastet mot kildekonteksten.\n"
                    "Rett bare tidsmessige feil og "
                    "motstridende tidsformer.\n\n"
                    "Regler:\n"
                    "- En dato før dagens dato er fortid.\n"
                    "- En dato etter dagens dato er framtid.\n"
                    "- Bruk fortidsform for passerte datoer.\n"
                    "- Ikke skriv «kommer», «blir lansert», "
                    "«vil bli tilgjengelig», «skal lanseres» "
                    "eller «forventes» om en dato som "
                    "allerede har passert.\n"
                    "- Ikke bruk «i dag» om en annen dato.\n"
                    "- Behold fakta, navn, tall og kilder.\n"
                    "- Ikke legg til nye opplysninger.\n"
                    "- Ikke forklar korrigeringen.\n"
                    "- Returner bare det ferdige svaret.\n"
                ),
            },
            {
                "role": "user",
                "content": (
                    "KILDEKONTEKST\n"
                    f"{source_context}\n\n"
                    "UTKAST SOM SKAL KONTROLLERES\n"
                    f"{draft}"
                ),
            },
        ]
