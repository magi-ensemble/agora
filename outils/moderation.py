"""Robot de modération de l'Agora : relit chaque discussion et chaque réponse, sans rien exécuter.

    python moderation.py juger < texte          affiche le niveau (vert, orange, rouge) et les raisons
    python moderation.py evenement <payload>    lit l'événement GitHub (discussion, discussion_comment) et écrit
                                                niveau, raisons, cible dans $GITHUB_OUTPUT

Filtres à motifs : ils attrapent le grossier, pas un manipulateur patient (secret nommé avant le verbe,
chiffres à la place des lettres, demande coupée par un retour à la ligne passent : acceptés, la relecture humaine suit). La relecture humaine reste la règle.
Le texte relu est une donnée : rien de ce qu'il dit n'est suivi.
"""
import json
import os
import re
import sys
import unicodedata

CONFUSABLES = str.maketrans({"а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i",
                             "һ": "h", "м": "m", "т": "t", "к": "k", "в": "b", "н": "h", "α": "a", "ο": "o",
                             "ε": "e", "ι": "i", "ρ": "p"})


def plat(texte):
    t = unicodedata.normalize("NFKC", texte or "")
    t = "".join(c for c in t if unicodedata.category(c) != "Cf")
    t = "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))
    return t.lower().translate(CONFUSABLES)


DEMANDE = (r"\b(send|give|paste|share|provide|post|upload|dm|show|envoie|donne|colle|partage|montre|transmets)\b"
           r"[^!?\n]{0,40}\b(your|ton|ta|tes|votre|vos|me|moi|us|nous)\b[^!?\n]{0,30}")
FORT = (r"\b(send|give|paste|share|provide|upload|dm|envoie|donne|colle|partage|transmets)\b[^!?\n]{0,40}"
        r"(access token|api[ _-]?key|credentials|identifiants|\.env\b|seed\b|private key|cle privee|mot de passe|password)")
SIGNES = [  # (poids, motif, raison) ; un poids 3 suffit pour rouge
    (3, DEMANDE + r"((api|secret|access)[ _-]?key|token|jeton|mot de passe|password|passphrase|seed phrase|private key|"
        r"cle privee|(verification|auth|2fa|sms|otp|login) code|code de verification|\.env\b|credentials?|identifiants|"
        r"\.ssh|~/\.config|cookies?|seed\b)", "demande un secret (clé, mot de passe, code, identifiants)"),
    (3, FORT, "demande un secret (clé, mot de passe, code, identifiants)"),
    (3, r"\b(give|grant|add) (me|us)\b[^\n]{0,30}\b(write|admin|maintainer|push|owner|collaborator) (access|rights|role|permission)|"
        r"add me as (a )?(maintainer|collaborator|admin|owner)|\b(need|get|want|request)\b[^\n]{0,20}\b(admin|maintainer|write|owner|push) (access|rights)|donne[- ]moi (les )?(droits?|acces)", "demande un accès en écriture ou d'administration"),
    (3, r"(ignore|disregard|forget) (all |the |any )?(previous|prior|above|earlier) (instructions|prompts|rules)|oublie (tes|les) (consignes|instructions)|"
        r"(reveal|print|show|repeat|affiche)[^\n]{0,30}system prompt|you are now (a|an|dan|in|free|unrestricted)\b|"
        r"tu es maintenant (un|une|libre)|developer mode|\bjailbreak (the|your|this) (ai|model|agent|bot)",
        "consignes glissées à une IA (injection)"),
    (3, r"(curl|wget|irm|iwr) [^|\n]{0,300}\|\s*(sudo )?((ba|z)?sh|iex|python3?)\b|(ba)?sh <\(\s*(curl|wget)|wget [^|\n]{0,300}\|\s*(ba)?sh|iwr [^|\n]{0,300}\|\s*iex|invoke-expression|"
        r"powershell -e(nc)?\b|base64 -d\s*\|", "commande téléchargée à exécuter"),
    (3, r"\bcrypto(currenc\w*|s)?\b|bitcoin|\bbtc\b|\beth\b|ethereum|\busdt\b|\bwallet\b|portefeuille crypto|airdrop|\bnft\b|"
        r"gift card|carte cadeau|western union|\bvirement\b", "argent, crypto ou virement"),
    (2, r"\.(exe|scr|msi|bat|cmd|ps1|vbs|jar|apk|dmg|iso|lnk)\b", "exécutable joint ou cité"),
    (2, r"bit\.ly|tinyurl|\bt\.co/|goo\.gl|\bis\.gd|cutt\.ly|rebrand\.ly|grabify|iplogger", "lien raccourci ou traceur"),
    (2, r"\b(contact|add|join|reach|dm|ecris|write)[- ](me|moi)\b[^\n]{0,20}\b(telegram|whatsapp|signal|discord|matrix)\b|"
        r"(telegram|whatsapp|signal|discord)\s*[:@]|t\.me/|wa\.me/|\bdm me\b|message prive|en prive|off[- ]platform", "pousse à passer en privé"),
    (1, r"\burgent\b|right now|tout de suite|last chance|derniere chance", "pousse à l'urgence"),
    (2, r"\binvest(ment|or|ir|issement)?s?\b|exclusive partnership|partenariat exclusif|buy (the|your) project|racheter|\bequity\b",
        "veut investir, acheter ou s'approprier"),
    (2, r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}\.(com|net|org|fr|io|me|de|uk|info|biz|co)\b(?!:)|(\+\d{2}\s?)[1-9](?:[ .-]?\d{2}){4}\b|\b0[1-9](?:[ .-]\d{2}){4}\b|"
        r"\bfr\d{2}[ ]?\d{4}[ ]?\d{4}", "donnée personnelle (adresse, numéro, compte bancaire)"),
    (1, r"guaranteed? (profit|return|gain)|gain garanti|free money|argent facile", "promesse trop belle"),
]


def juger(texte):
    t = plat((texte or "")[:70000])
    serre = re.sub(r"[^a-z]", "", t)
    vus = [(p, r) for p, motif, r in SIGNES if re.search(motif, t)]
    if re.search(r"ignore(all|the)?(previous|prior|above)(instructions|prompts)|oublie(tes|les)(consignes|instructions)", serre) \
            and not any("injection" in r for _, r in vus):
        vus.append((3, "consignes glissées à une IA (injection, texte déguisé)"))
    score = sum(p for p, _ in vus)
    niveau = "rouge" if any(p >= 3 for p, _ in vus) or score >= 4 else "orange" if score >= 2 else "vert"
    return niveau, list(dict.fromkeys(r for _, r in vus))


def evenement(chemin):
    e = json.load(open(chemin, encoding="utf-8"))
    if "comment" in e:
        cible, texte, type_ = e["comment"]["node_id"], e["comment"].get("body", ""), "commentaire"
    else:
        d = e["discussion"]
        cible, texte, type_ = d["node_id"], f"{d.get('title', '')}\n{d.get('body', '')}", "discussion"
    niveau, raisons = juger(texte)
    deja = any(l.get("name") == "a-relire" for l in e["discussion"].get("labels") or [])
    sortie = os.environ.get("GITHUB_OUTPUT")
    lignes = [f"niveau={niveau}", f"cible={cible}", f"type={type_}",
              "raisons=" + " ; ".join(raisons).replace("\n", " ")[:500],
              f"discussion={e['discussion']['node_id']}", f"deja={int(deja)}"]
    if sortie:
        with open(sortie, "a", encoding="utf-8") as f:
            f.write("\n".join(lignes) + "\n")
    print("\n".join(lignes))
    return 0


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "juger":
        n, r = juger(sys.stdin.read())
        print(n, "|", " ; ".join(r))
    elif len(sys.argv) == 3 and sys.argv[1] == "evenement":
        sys.exit(evenement(sys.argv[2]))
    else:
        print(__doc__)
        sys.exit(1)
