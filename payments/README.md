# FattiTrovareIA · pagamento di prova (staging privato)

Due offerte fisse calcolate sul server: correzioni scritte €29 e intervento su una pagina con nuova prova €149. Entrambe una tantum. Questa cartella non è distribuita da GitHub Pages: manca volutamente qualsiasi bottone di acquisto pubblico. Non accetta pagamenti reali.

## Collaudo locale
Python 3.11+ (solo libreria standard). Eseguire `python -m unittest -v` in questa cartella. I test avviano un server HTTP locale e usano gestori simulati; nessuna richiesta autentica viene inviata ai provider.

Per avviare: `export FT_ACCESS="$(python -c 'import secrets; print(secrets.token_urlsafe(24))')" ` configura una password nuova, da conservare privatamente. Impostare nel terminale le sole variabili di prova richieste, non salvare segreti nel repository. Avviare `python server.py` e aprire http://127.0.0.1:8098 con utente `pilot` e password `FT_ACCESS`. Per una VPS, lasciare il servizio su loopback, usare un host di staging HTTPS separato dietro reverse proxy, e impostare `FT_ORIGIN` con l'origine esterna esatta, senza slash finale. Non esporre porte nuove senza verificare proxy e isolamento.

- Stripe: `STRIPE_TEST_SECRET` (solo chiave di test); per notifiche firmate `STRIPE_TEST_WEBHOOK`, registrando il percorso HTTPS `/webhook/stripe` oppure usando l'inoltro locale di Stripe CLI in modalità test. Provare successo, rifiuto, annullamento e ripetizione del ritorno. Il ritorno non basta: viene riletto lo stato della sessione dal server Stripe. [Checkout](https://docs.stripe.com/checkout/fulfillment) · [Firma](https://docs.stripe.com/webhooks/signature)
- PayPal: `PAYPAL_SANDBOX_CLIENT` e `PAYPAL_SANDBOX_SECRET` da un'app Sandbox, più un acquirente sandbox separato. Avviare l'ordine, approvarlo ospitato da PayPal, poi confermare nel backend di test. Verifica identificatore, importo e valuta prima della cattura e verifica l'esito completato. Provare anche annullamento e ripetizione. Non c'è ancora un webhook PayPal: se l'acquirente non torna, nessuna cattura viene avviata dal server. [Orders v2](https://developer.paypal.com/api/orders/v2)
- Senza credenziali, i pulsanti del collaudo non compaiono. Nessun dato di carta viene raccolto; il registro SQLite contiene solo riferimenti e stati di prova, da tenere fuori da Git.

## Prima di vendere
Completare un giro end-to-end con entrambi i provider e credenziali sandbox autentiche. Poi progetto separato per attivazione live: account commerciante, riconciliazione PayPal/webhook, ricevute o fatture, gestione annulli/rimborsi, termini e privacy, dispiegamento HTTPS, controllo accessi e collegamento del sito commerciale. Non basta sostituire le chiavi: le API PayPal di produzione e le sessioni Stripe live sono intenzionalmente escluse. Nessun ordine di prova attiva servizi o invia email.
