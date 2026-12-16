"""Common medication names, for suggesting the right spelling of a name the
phone misheard ("synthroyd" -> Synthroid). Only ever a suggestion the person taps;
nothing is renamed on its own. Generic and brand names, US usage."""
from __future__ import annotations

from difflib import SequenceMatcher, get_close_matches

NAMES = """
Abilify Accupril Acetaminophen Aciphex Actos Acyclovir Adderall Advair Advil Albuterol
Aldactone Alendronate Aleve Allegra Allopurinol Alprazolam Altace Amaryl Ambien Amiodarone
Amitriptyline Amlodipine Amoxicillin Anastrozole Apixaban Apriso Aricept Aripiprazole
Asacol Aspirin Atenolol Ativan Atorvastatin Azithromycin Bactrim Benadryl Benazepril
Benicar Biktarvy Bisoprolol Brilinta Budesonide Bumetanide Bupropion Buspirone Bystolic
Calcium Carbamazepine Carbidopa Cardizem Carvedilol Celebrex Celecoxib Celexa Cephalexin
Cetirizine Chlorthalidone Cialis Cipro Ciprofloxacin Citalopram Clarithromycin Claritin
Clonazepam Clonidine Clopidogrel Colchicine Concerta Coreg Cosentyx Coumadin Cozaar
Crestor Cyclobenzaprine Cymbalta Dapagliflozin Depakote Dexamethasone Dexilant Diazepam
Diclofenac Dicyclomine Digoxin Diltiazem Diovan Diphenhydramine Divalproex Doxazosin
Doxycycline Dulaglutide Duloxetine Dupixent Effexor Eliquis Emgality Empagliflozin
Enalapril Entresto Entyvio Escitalopram Esomeprazole Estradiol Eszopiclone Famotidine
Farxiga Fenofibrate Ferrous Finasteride Flomax Flonase Fluconazole Fluoxetine Fluticasone
Folic Fosamax Furosemide Gabapentin Gemfibrozil Glimepiride Glipizide Glucophage
Glyburide Humalog Humira Hydralazine Hydrochlorothiazide Hydrocodone Hydroxychloroquine
Hydroxyzine Ibuprofen Imitrex Imodium Insulin Invokana Irbesartan Isosorbide Jardiance
Januvia Keppra Ketorolac Klonopin Labetalol Lamictal Lamotrigine Lansoprazole Lantus
Lasix Letrozole Levemir Levetiracetam Levofloxacin Levothyroxine Lexapro Lialda
Linzess Lipitor Liraglutide Lisinopril Lithium Livalo Loperamide Loratadine Lorazepam
Losartan Lovastatin Lyrica Magnesium Maxalt Meclizine Medrol Melatonin Meloxicam
Memantine Mesalamine Metformin Methadone Methimazole Methocarbamol Methotrexate
Methylphenidate Methylprednisolone Metoclopramide Metolazone Metoprolol Metronidazole
Mirtazapine Mobic Montelukast Morphine Motrin Mounjaro Multivitamin Mupirocin Myrbetriq
Naltrexone Naproxen Nebivolol Neurontin Nexium Nifedipine Nitrofurantoin Nitroglycerin
Norco Nortriptyline Nurtec Nystatin Olanzapine Olmesartan Omeprazole Ondansetron Otezla
Oxybutynin Oxycodone Ozempic Pantoprazole Paroxetine Paxil Pepcid Percocet Phentermine
Pioglitazone Plavix Potassium Pradaxa Pravastatin Prednisolone Prednisone Pregabalin
Premarin Prilosec Pristiq Promethazine Propranolol Protonix Prozac Qulipta Quetiapine
Ramipril Ranitidine Repatha Restasis Rexulti Rinvoq Risperdal Risperidone Rizatriptan
Ropinirole Rosuvastatin Rybelsus Semaglutide Seroquel Sertraline Sildenafil Simvastatin
Singulair Sitagliptin Skyrizi Spiriva Spironolactone Stelara Sucralfate Sumatriptan
Symbicort Synthroid Tadalafil Tamoxifen Tamsulosin Temazepam Terazosin Tirzepatide
Tizanidine Topamax Topiramate Toprol Tradjenta Tramadol Trazodone Trelegy Trintellix
Trulicity Tylenol Ubrelvy Valacyclovir Valium Valsartan Valtrex Venlafaxine Ventolin
Verapamil Viagra Vitamin Voltaren Vraylar Vyvanse Warfarin Wegovy Wellbutrin Xanax
Xarelto Xeljanz Xifaxan Zepbound Zetia Ziac Zofran Zoloft Zolpidem Zyrtec
""".split()
EXTRA = ["Vitamin D", "Vitamin D3", "Vitamin B12", "Vitamin C", "Fish Oil", "Folic Acid",
         "Omega 3", "CoQ10", "Biotin", "Probiotic", "Turmeric", "Zinc", "Iron"]
ALL = NAMES + EXTRA
_LOWER = {n.lower(): n for n in ALL}


def known(name: str) -> bool:
    return name.strip().lower() in _LOWER


def suggest(heard: str, cutoff: float = 0.65) -> str | None:
    """The likely intended name, or None when the heard name is already a known
    name or nothing is close enough to be worth offering."""
    low = " ".join(heard.lower().split())
    if not low or low in _LOWER:
        return None
    hit = get_close_matches(low, list(_LOWER), n=1, cutoff=cutoff)
    if not hit:
        # "zorbo a": try without a trailing single letter
        first = low.split()[0]
        if first != low:
            hit = get_close_matches(first, list(_LOWER), n=1, cutoff=cutoff)
    if not hit or SequenceMatcher(None, low, hit[0]).ratio() >= 0.999:
        return None
    return _LOWER[hit[0]]
