# TP4 - Infrastructure as Code Security (INF8102)

Aurélien Gilliot (2556606) - Polytechnique Montréal, automne 2026.

Déploiement d'une infrastructure AWS avec Python (troposphere + boto3),
puis analyse de sécurité du code IaC avec Trivy.

## Prérequis
- Python 3, `pip install -r requirements.txt`
- Compte AWS (région `us-east-1`), clé KMS `polystudent-kms1`, rôle `LabRole`
- Trivy et jq pour la question 4

## Structure
- `scripts/` : scripts Python (un par question)
- `templates/` : templates CloudFormation générés
- `scan/` : rapports Trivy et `cve.json`
- `captures/` : preuves d'exécution
- `rapport/` : rapport final (PDF)

## Exécution (depuis `scripts/`)
| Question | Commande |
|---|---|
| Q1 VPC | `python3 vpc_tp4.py` |
| Q2 S3 | `python3 s3_tp4.py` |
| Q3.1 Flow logs | `python3 vpc_tp4_flowlogs.py --allow-kms` |
| Q3.2 EC2 + alarmes | `python3 vpc_tp4_ec2.py` |
| Q3.3.1 Réplication | `python3 s3_tp4_replication.py` |
| Q3.3.2 CloudTrail | `python3 s3_tp4_cloudtrail.py --wait-logs` |

Option `--template-only` : génère le JSON sans déployer.
Les templates sont écrits dans le dossier courant.
`--delete` (Q1, Q2) supprime la pile.

## Q4 : Trivy
Voir le rapport. Le scanner `vuln` est désactivé (base trop grande pour
l'espace de CloudShell) : `--scanners secret,misconfig`.

## Choix
- Région `us-east-1` (permissions du compte de laboratoire)
- Noms de buckets suffixés `-aurelien` (unicité globale)