"""NLP + machine learning: guess a parameter's type from its name.

Character n-gram TF-IDF features feed a scikit-learn logistic regression.
The training data is the small labelled list of common parameter names below,
so treat predictions as hints. Type annotations, defaults and code usage
always take priority (see function_analyzer.py).
"""
from functools import lru_cache

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold, cross_val_score
from sklearn.pipeline import make_pipeline

TRAINING_DATA = {
    "int": """n num count index idx age year month day size length width_px quantity qty
        total_items number integer limit offset page retries port id user_id item_id k
        position rank level steps attempts max_count num_items seconds minutes rows cols
        start end stop step
        user_count total_count max_size min_count page_size num_rows retry_count batch_size student_age order_id line_number max_length""",
    "float": """price amount rate ratio percent percentage discount tax salary balance
        weight height width radius area distance temperature score average mean total
        cost fee interest x y z value_float principal speed velocity latitude longitude
        celsius fahrenheit a b
        total_price unit_price tax_rate interest_rate body_weight total_amount avg_score discount_rate net_salary exchange_rate max_temp""",
    "str": """name text string message title label path filename file_name url email
        username password word sentence prefix suffix key description city country
        address content query code token format pattern separator char first_name
        last_name msg line s
        user_name full_name file_path search_query error_message email_address phone_number api_key base_url input_text page_title""",
    "bool": """flag enabled disabled is_active is_valid verbose debug force strict reverse
        ascending recursive visible has_value should_save active success ignore_case
        include_all dry_run overwrite is_admin can_edit allow_empty case_sensitive
        is_enabled is_empty is_done has_access use_cache is_deleted show_all auto_save is_logged_in skip_errors""",
    "list": """items values numbers data_list elements array lst nums words records
        entries prices scores names list_of_ids sequence collection results rows_list
        users products marks arr samples points
        user_list item_list file_list input_values test_scores order_items tags names_list int_list ids""",
    "dict": """config options settings mapping data_dict params metadata headers payload
        record user_info kwargs_dict lookup table attributes properties dictionary
        context env counts_by_key json_body inventory profile
        user_data config_dict settings_map user_dict price_map response_data query_params custom_headers row_dict meta_info""",
}


def _dataset():
    names, labels = [], []
    for label, words in TRAINING_DATA.items():
        for word in words.split():
            names.append(word)
            labels.append(label)
    return names, labels


def _build():
    return make_pipeline(
        TfidfVectorizer(analyzer="char_wb", ngram_range=(1, 4)),
        LogisticRegression(C=20, max_iter=2000),
    )


@lru_cache(maxsize=1)
def get_model():
    return _build().fit(*_dataset())


def predict_type(name):
    """Return (type_name, confidence between 0 and 1)."""
    model = get_model()
    probabilities = model.predict_proba([name.lower()])[0]
    best = probabilities.argmax()
    return str(model.classes_[best]), float(probabilities[best])


@lru_cache(maxsize=1)
def cross_validation_accuracy():
    names, labels = _dataset()
    folds = StratifiedKFold(n_splits=5, shuffle=True, random_state=0)
    return float(cross_val_score(_build(), names, labels, cv=folds).mean())
