# Avlysningstider för svenska skjut- och övningsfält

Datafilerna som appen Skjutfältskoll läser. De uppdateras automatiskt flera gånger om dagen.

- `avlysningar.json`: avlysningar, tolkade ur Försvarsmaktens anslag. Tiderna är svensk tid.
- `granser.json`: ungefärliga gränser för fälten (GeoJSON).
- `hamtare/`: programmet som hämtar och tolkar anslagen. Det körs av [Hämta avlysningar](../../actions/workflows/hamta.yml).
- `rapport/`: hur den senaste hämtningen gick, och det som redan är läst.

Ändra inte i `hamtare/` här. Koden testas i ett annat repo och kopieras hit när testerna är gröna.

**Lita alltid på skyltar, bommar och vakter på plats först.** Uppgifterna är tolkade automatiskt och kan vara fel eller gamla. De kommer inte från Försvarsmakten och är inte godkända av Försvarsmakten. Originalen finns på [Försvarsmaktens sida om skjutfält och förbud](https://www.forsvarsmakten.se/regler-och-tillstand/skjutfalt-och-forbud/).

## Licens

`granser.json` och gränserna i `hamtare/`: © OpenStreetMaps bidragsgivare, [ODbL 1.0](https://opendatacommons.org/licenses/odbl/).
