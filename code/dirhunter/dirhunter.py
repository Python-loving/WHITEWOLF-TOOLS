import hashlib
import io
import json
import os
import secrets
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import redirect_stdout
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit, urlunsplit

import easyjson
import requests
from easyjson import core
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    TaskProgressColumn,
    TextColumn,
    TimeElapsedColumn,
)
from rich.table import Table

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

TIMEOUT_SECONDS = 5.0
MAX_WORKERS = 20
DEFAULT_WORKERS = 10
BASELINE_PROBES = 3
MAX_REDIRECTS = 5
REDIRECT_CODES = {301, 302, 303, 307, 308}
INTERESTING_CODES = {200, 201, 204, 301, 302, 303, 307, 308, 401, 403, 500, 502, 503}
LIBELLES_STATUT = {
    200: "OK",
    301: "Redirect permanente",
    302: "Redirect temporaire",
    403: "Accès interdit",
    404: "Introuvable",
    500: "Erreur serveur",
}

BANNER = r"""
███████╗██╗████████╗███████╗    ██╗   ██╗██████╗ ██╗
██╔════╝██║╚══██╔══╝██╔════╝    ██║   ██║██╔══██╗██║
███████╗██║   ██║   █████╗      ██║   ██║██████╔╝██║
╚════██║██║   ██║   ██╔══╝      ██║   ██║██╔══██╗██║
███████║██║   ██║   ███████╗    ╚██████╔╝██║  ██║███████╗
╚══════╝╚═╝   ╚═╝   ╚══════╝     ╚═════╝ ╚═╝  ╚═╝╚══════╝
"""

console = Console()


class DirHunterError(Exception):
    pass


@dataclass
class ScanResult:
    index: int
    path: str
    url: str
    status: int
    size: int
    digest: str
    interesting: bool
    redirect_url: str | None = None
    final_status: int | None = None
    soft_404: bool = False
    error: str | None = None
    duplicate: bool = False


def afficher_erreur(message: str) -> None:
    console.print(f"[bold red]Erreur[/] : {escape(message)}")


def afficher_banniere() -> None:
    console.print(Panel(BANNER.strip(), title="DirHunter", border_style="magenta"))


def normaliser_url(site: str) -> str:
    valeur = site.strip()
    if not valeur:
        raise DirHunterError("Aucune URL fournie.")
    if "://" not in valeur:
        raise DirHunterError("L'URL doit commencer par http:// ou https://.")
    parties = urlsplit(valeur)
    if parties.scheme not in ("http", "https") or not parties.netloc or not parties.hostname:
        raise DirHunterError("URL invalide : utilise par exemple https://youtube.com.")
    if parties.username or parties.password:
        raise DirHunterError("Les identifiants dans l'URL ne sont pas acceptés.")
    return urlunsplit((parties.scheme, parties.netloc, parties.path.rstrip("/"), "", ""))


def sans_query_fragment(url: str) -> str:
    parties = urlsplit(url)
    return urlunsplit((parties.scheme, parties.netloc, parties.path.rstrip("/"), "", ""))


def formater_erreur_http(erreur: requests.exceptions.RequestException) -> str:
    if isinstance(erreur, requests.exceptions.Timeout):
        return "timeout dépassé"
    if isinstance(erreur, requests.exceptions.TooManyRedirects):
        return "trop de redirections"
    if isinstance(erreur, requests.exceptions.SSLError):
        return "erreur SSL"
    if isinstance(erreur, requests.exceptions.ConnectionError):
        return "connexion impossible"
    if isinstance(erreur, requests.exceptions.InvalidURL):
        return "URL invalide"
    return str(erreur)


def effectuer_get(url: str) -> requests.Response:
    with requests.Session() as session:
        session.max_redirects = MAX_REDIRECTS
        session.headers.update({"User-Agent": "DirHunter/1.0"})
        return session.get(url, timeout=TIMEOUT_SECONDS, allow_redirects=False)


def verifier_site(site: str) -> str:
    base = normaliser_url(site)
    domaine_autorise = urlsplit(base).hostname
    courante = base

    for _ in range(MAX_REDIRECTS):
        try:
            reponse = effectuer_get(courante)
        except requests.exceptions.RequestException as erreur:
            raise DirHunterError(f"Site inaccessible : {formater_erreur_http(erreur)}")

        if reponse.status_code >= 400:
            raise DirHunterError(f"Le site a répondu avec le statut {reponse.status_code}.")

        if reponse.status_code not in REDIRECT_CODES:
            return sans_query_fragment(courante)

        destination = reponse.headers.get("Location")
        if not destination:
            return sans_query_fragment(courante)

        courante = urljoin(courante, destination)
        if urlsplit(courante).hostname != domaine_autorise:
            raise DirHunterError("Le site redirige vers un autre domaine non autorisé.")

    raise DirHunterError("Trop de redirections lors de la vérification du site.")


def confirmer_autorisation(base: str) -> bool:
    reponse = console.input(
        f"Tu possèdes {escape(base)} ou tu as une autorisation explicite ? [o/N] : "
    )
    return reponse.strip().lower() in ("o", "oui", "y", "yes")


def demander_workers() -> int:
    saisie = console.input(
        f"Nombre de threads (1-{MAX_WORKERS}, défaut {DEFAULT_WORKERS}) : "
    ).strip()
    if not saisie:
        return DEFAULT_WORKERS
    try:
        valeur = int(saisie)
    except ValueError:
        raise DirHunterError("Le nombre de threads doit être un entier.")
    if not 1 <= valeur <= MAX_WORKERS:
        raise DirHunterError(f"Le nombre de threads doit être compris entre 1 et {MAX_WORKERS}.")
    return valeur


def nettoyer_entree(entree: str) -> str | None:
    valeur = entree.strip()
    if not valeur or valeur.startswith(("#", ";", "//")):
        return None
    for marqueur in (" #", " //", " ;"):
        if marqueur in valeur:
            valeur = valeur.split(marqueur, 1)[0].rstrip()
    valeur = valeur.lstrip("/")
    return valeur or None


def charger_wordlist() -> list[str]:
    chemin = os.path.join(os.path.dirname(__file__), "wordlist.json")
    if not os.path.isfile(chemin):
        raise DirHunterError(f"Wordlist introuvable : {chemin}")

    try:
        with redirect_stdout(io.StringIO()):
            entrees = core.read_chaine(chemin, "wordlist")
    except KeyError:
        raise DirHunterError('Clé "wordlist" absente du fichier wordlist.json.')
    except (ValueError, OSError, TypeError) as erreur:
        raise DirHunterError(f"Lecture de la wordlist impossible : {erreur}")

    if not isinstance(entrees, list):
        raise DirHunterError('La clé "wordlist" doit contenir une liste.')

    resultats: list[str] = []
    vus: set[str] = set()
    for entree in entrees:
        if not isinstance(entree, str):
            continue
        propre = nettoyer_entree(entree)
        if propre and propre not in vus:
            vus.add(propre)
            resultats.append(propre)

    if not resultats:
        raise DirHunterError("La wordlist ne contient aucun chemin exploitable.")
    return resultats


def calculer_signature(status: int, contenu: bytes) -> tuple[int, int, str]:
    return (status, len(contenu), hashlib.sha256(contenu).hexdigest())


def generer_signatures_404(base: str) -> set[tuple[int, int, str]]:
    signatures: set[tuple[int, int, str]] = set()
    for _ in range(BASELINE_PROBES):
        url = f"{base}/{secrets.token_hex(12)}"
        try:
            reponse = effectuer_get(url)
        except requests.exceptions.RequestException:
            continue
        signatures.add(calculer_signature(reponse.status_code, reponse.content))
    return signatures


def resoudre_statut_final(url: str, domaine_autorise: str | None) -> int | None:
    courante = url
    for _ in range(MAX_REDIRECTS):
        if domaine_autorise and urlsplit(courante).hostname != domaine_autorise:
            return None
        try:
            reponse = effectuer_get(courante)
        except requests.exceptions.RequestException:
            return None
        if reponse.status_code not in REDIRECT_CODES:
            return reponse.status_code
        destination = reponse.headers.get("Location")
        if not destination:
            return reponse.status_code
        courante = urljoin(courante, destination)
    return None


def tester_chemin(
    index: int,
    base: str,
    chemin: str,
    signatures: set[tuple[int, int, str]],
    domaine_autorise: str | None,
) -> ScanResult:
    url = f"{base}/{chemin}"
    try:
        reponse = effectuer_get(url)
    except requests.exceptions.RequestException as erreur:
        return ScanResult(
            index=index,
            path=chemin,
            url=url,
            status=0,
            size=0,
            digest="",
            interesting=False,
            error=formater_erreur_http(erreur),
        )

    status = reponse.status_code
    signature = calculer_signature(status, reponse.content)
    interesting = status in INTERESTING_CODES
    soft_404 = False

    if interesting and signature in signatures:
        interesting = False
        soft_404 = True

    redirect_url: str | None = None
    final_status: int | None = None
    if status in REDIRECT_CODES:
        destination = reponse.headers.get("Location")
        if destination:
            redirect_url = urljoin(url, destination)
            final_status = resoudre_statut_final(redirect_url, domaine_autorise)

    return ScanResult(
        index=index,
        path=chemin,
        url=url,
        status=status,
        size=signature[1],
        digest=signature[2],
        interesting=interesting,
        redirect_url=redirect_url,
        final_status=final_status,
        soft_404=soft_404,
    )


def style_statut(status: int) -> str:
    if 200 <= status < 300:
        return "bold green"
    if status in REDIRECT_CODES:
        return "bold cyan"
    if status == 403:
        return "bold yellow"
    if status == 404:
        return "dim"
    if 500 <= status < 600:
        return "bold red"
    return "yellow"


def libelle_statut(status: int) -> str:
    return LIBELLES_STATUT.get(status, "HTTP")


def afficher_resultat(resultat: ScanResult, sortie: Console) -> None:
    style = style_statut(resultat.status)
    ligne = (
        f"[{style}]{resultat.status} {escape(libelle_statut(resultat.status))}[/] "
        f"{escape(resultat.url)} [dim]({resultat.size} octets)[/]"
    )
    if resultat.redirect_url:
        cible = str(resultat.final_status) if resultat.final_status is not None else "non résolue"
        ligne += f" [cyan]→ {escape(resultat.redirect_url)} ({cible})[/]"
    sortie.print(ligne)


def lancer_scan(
    base: str,
    chemins: list[str],
    signatures: set[tuple[int, int, str]],
    workers: int,
) -> list[ScanResult]:
    resultats: list[ScanResult] = []
    domaine_autorise = urlsplit(base).hostname
    colonnes = (
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        MofNCompleteColumn(),
        TaskProgressColumn(),
        TimeElapsedColumn(),
    )

    with Progress(*colonnes, console=console) as progression:
        id_tache = progression.add_task("[cyan]Fuzzing", total=len(chemins))
        with ThreadPoolExecutor(max_workers=workers) as executeur:
            futures = [
                executeur.submit(tester_chemin, index, base, chemin, signatures, domaine_autorise)
                for index, chemin in enumerate(chemins)
            ]
            for futur in as_completed(futures):
                resultat = futur.result()
                resultats.append(resultat)
                progression.advance(id_tache)
                if resultat.error:
                    progression.console.print(
                        f"[yellow]![/] {escape(resultat.url)} : {escape(resultat.error)}"
                    )
                elif resultat.interesting:
                    afficher_resultat(resultat, progression.console)

    return resultats


def filtrer_resultats(resultats: list[ScanResult]) -> tuple[list[ScanResult], int]:
    uniques: list[ScanResult] = []
    vus: set[tuple[int, int, str]] = set()
    masques = 0

    for resultat in sorted(resultats, key=lambda element: element.index):
        if not resultat.interesting or resultat.error:
            continue
        signature = (resultat.status, resultat.size, resultat.digest)
        if signature in vus:
            resultat.duplicate = True
            masques += 1
            continue
        vus.add(signature)
        uniques.append(resultat)

    return uniques, masques


def exporter_resultats(
    base: str,
    date_scan: str,
    duree: float,
    chemins_testes: int,
    resultats: list[ScanResult],
    doublons: int,
    pages_filtrees: int,
    erreurs: int,
) -> str:
    chemin = os.path.join(os.path.dirname(__file__), "results.json")
    donnees = {
        "site": base,
        "date_scan": date_scan,
        "duree_secondes": round(duree, 2),
        "chemins_testes": chemins_testes,
        "resultats_interessants": len(resultats),
        "reponses_identiques_masquees": doublons,
        "pages_erreur_filtrees": pages_filtrees,
        "erreurs": erreurs,
        "resultats": [
            {
                "path": f"/{resultat.path}",
                "url": resultat.url,
                "status": resultat.status,
                "size": resultat.size,
                "hash_sha256": resultat.digest,
                "redirect_url": resultat.redirect_url,
                "final_status": resultat.final_status,
            }
            for resultat in resultats
        ],
    }

    try:
        easyjson.write(chemin, json.dumps(donnees, ensure_ascii=False, indent=4))
    except (OSError, ValueError) as erreur:
        raise DirHunterError(f"Export JSON impossible : {erreur}")
    return chemin


def afficher_resume(
    base: str,
    date_scan: str,
    duree: float,
    chemins_testes: int,
    resultats: list[ScanResult],
    doublons: int,
    pages_filtrees: int,
    erreurs: int,
    chemin_export: str,
) -> None:
    tableau = Table(title="Résumé DirHunter")
    tableau.add_column("Élément", style="cyan")
    tableau.add_column("Valeur")
    lignes = (
        ("Site", base),
        ("Date du scan", date_scan),
        ("Durée", f"{duree:.2f} s"),
        ("Chemins testés", chemins_testes),
        ("Résultats intéressants", len(resultats)),
        ("Réponses identiques masquées", doublons),
        ("Pages d'erreur filtrées", pages_filtrees),
        ("Sondes de filtrage", BASELINE_PROBES),
        ("Erreurs réseau", erreurs),
        ("Export", chemin_export),
    )
    for element, valeur in lignes:
        tableau.add_row(element, str(valeur))
    console.print(tableau)


def verification() -> None:
    afficher_banniere()
    site = console.input("Met l'url du site a testé -> exemple (https://monsite.fr) : ")

    try:
        base_saisie = normaliser_url(site)
        if not confirmer_autorisation(base_saisie):
            console.print("[yellow]Scan annulé.[/]")
            return

        base = verifier_site(base_saisie)
        console.print(f"[bold green]Site accessible[/] : {escape(base)}")

        chemins = charger_wordlist()
        workers = demander_workers()
        signatures = generer_signatures_404(base)

        console.print(
            f"[dim]{len(chemins)} chemins · {workers} threads · timeout {TIMEOUT_SECONDS}s[/]"
        )
        debut = time.perf_counter()
        date_scan = datetime.now(timezone.utc).isoformat(timespec="seconds")

        resultats_bruts = lancer_scan(base, chemins, signatures, workers)
        duree = time.perf_counter() - debut

        resultats, doublons = filtrer_resultats(resultats_bruts)
        pages_filtrees = sum(1 for resultat in resultats_bruts if resultat.soft_404)
        erreurs = sum(1 for resultat in resultats_bruts if resultat.error)

        chemin_export = exporter_resultats(
            base,
            date_scan,
            duree,
            len(chemins),
            resultats,
            doublons,
            pages_filtrees,
            erreurs,
        )
        afficher_resume(
            base,
            date_scan,
            duree,
            len(chemins),
            resultats,
            doublons,
            pages_filtrees,
            erreurs,
            chemin_export,
        )
    except DirHunterError as erreur:
        afficher_erreur(str(erreur))


if __name__ == "__main__":
    verification()
