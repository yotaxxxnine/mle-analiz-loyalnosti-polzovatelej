# Импортируем стандартную библиотеку для работы с операционной системой
import os

# Импортируем библиотеки для работы с данными
import pandas as pd

# Импортируем библиотеку для работы с базой данных PostgreSQL
from sqlalchemy import create_engine 

# Загружаем библиотеки для работы со скрытыми параметрами
from dotenv import load_dotenv

# Загружаем библиотеку для расчёта коэффициента корреляции phi_k
import phik


class DataProcessor:
    """Загружает, обрабатывает и анализирует данные Яндекс Афиши."""

    WEEKDAY_NAMES = {
        0: 'Понедельник',
        1: 'Вторник',
        2: 'Среда',
        3: 'Четверг',
        4: 'Пятница',
        5: 'Суббота',
        6: 'Воскресенье'
    }

    def __init__(self):
        """Инициализирует атрибуты класса и параметры подключения."""

        load_dotenv()

        self.db_config = {
            'user': os.getenv('DB_USER'),
            'pwd': os.getenv('DB_PWD'),
            'host': os.getenv('DB_HOST'),
            'port': os.getenv('DB_PORT'),
            'db': os.getenv('DB_NAME')
        }

        # Определяем пути к файлам
        self.data_path = 'data/purchases.csv'
        self.currency_path = 'data/final_tickets_tenge_df.csv'

        # Инициализируем датафреймы
        self.data = None
        self.currency_data = None
        self.user_profile = None

        # Инициализируем показатели предобработки
        self.initial_orders = 0
        self.duplicates_count = 0
        self.negative_count = 0
        self.outliers_count = 0
        self.revenue_p99 = None

        # Инициализируем показатели фильтрации профилей
        self.initial_users = 0
        self.removed_users = 0
        self.removed_orders = 0
        self.orders_p95 = None

    def extract_data(self):
        """Выгружает данные из PostgreSQL и сохраняет их в CSV-файл."""

        # Проверяем наличие файла purchases.csv
        if os.path.exists(self.data_path):
            print('Файл purchases.csv уже существует.')
            return
        
        # Формируем строку подключения
        connection_string = 'postgresql://{}:{}@{}:{}/{}'.format(
            self.db_config['user'],
            self.db_config['pwd'],
            self.db_config['host'],
            self.db_config['port'],
            self.db_config['db']
        )

        # Создаём подключение к БД
        engine = create_engine(connection_string)

        # Формируем SQL-запрос
        query = '''
            SELECT
                p.user_id, 
                p.device_type_canonical,
                p.order_id,
                p.created_dt_msk AS order_dt,
                p.created_ts_msk AS order_ts,
                p.currency_code,
                p.revenue,
                p.tickets_count,
                p.created_dt_msk::date - LAG(p.created_dt_msk::date) 
                    OVER(
                        PARTITION BY user_id
                        ORDER BY p.created_dt_msk
                    ) AS days_since_prev,
                e.event_id,
                e.event_name_code AS event_name,
                p.service_name,
                e.event_type_main,
                r.region_name,
                c.city_name
            FROM afisha.purchases AS p LEFT JOIN afisha.events AS e 
            USING(event_id)
            LEFT JOIN afisha.city AS c USING(city_id)
            LEFT JOIN afisha.regions AS r USING(region_id)

            WHERE p.device_type_canonical IN ('mobile' , 'desktop')
                AND e.event_type_main != 'фильм'

            ORDER BY user_id
        '''

        # Получаем данные из БД
        df = pd.read_sql_query(query, con=engine)

        # Сохраняем данные в CSV-файл
        df.to_csv(self.data_path, index=False)

    def load_data(self):
        """Загружает данные о заказах из CSV-файла."""
        self.data = pd.read_csv(self.data_path)

         # Сохраняем исходное количество заказов
        self.initial_orders = len(self.data)

    def load_currency_data(self):
        """Загружает данные о курсах валют из CSV-файла."""
        self.currency_data = pd.read_csv(self.currency_path)

    def _convert_types(self):
        """Преобразует типы данных исходных таблиц."""
        
        # Преобразуем дату заказа
        self.data['order_dt'] = pd.to_datetime(
            self.data['order_dt']
        )

        # Преобразуем дату и время заказа
        self.data['order_ts'] = pd.to_datetime(
            self.data['order_ts']
        )

        # Оптимизируем тип данных количества билетов
        self.data['tickets_count'] = pd.to_numeric(
            self.data['tickets_count'],
            downcast='integer'
        )

        # Преобразуем дату курса валют
        self.currency_data['data'] = pd.to_datetime(
            self.currency_data['data']
        )

    def _convert_currency(self):
        """Конвертирует выручку из тенге в российские рубли."""
        
        # Отбираем заказы в тенге и оставляем поля, нужные для пересчёта.
        kzt = self.data.loc[
            self.data['currency_code'] == 'kzt',
            ['order_id', 'order_dt', 'revenue']
        ]

        # Подбираем курс на дату заказа. В выборку попадут заказы, для которых есть курс.
        df_kzt = self.currency_data.merge(
            kzt,
            left_on='data',
            right_on='order_dt'
        )

        # Переводим выручку в рубли. Курс указан за 100 тенге.
        df_kzt['revenue_kzt_in_rub'] = (
            df_kzt['revenue'] / 100 * df_kzt['curs']
        )

        # Добавляем пересчитанные суммы в основной датафрейм, сохраняя все заказы.
        self.data = self.data.merge(
            df_kzt[['order_id', 'order_dt', 'revenue_kzt_in_rub']], 
            on=['order_id', 'order_dt'], 
            how='left'
        )

        # Переносим значения в итоговый столбец и удаляем временный.
        self.data['revenue_rub'] = self.data.pop('revenue_kzt_in_rub')

        # Для заказов в рублях копируем исходную выручку без пересчёта.
        is_rub = self.data['currency_code'].eq('rub')
        self.data.loc[is_rub, 'revenue_rub'] = self.data.loc[is_rub, 'revenue']

        # Проверяем результат конвертации валют
        if self.data['revenue_rub'].isna().any():
            raise ValueError(
                'Обнаружены пропуски в выручке после конвертации валют'
            )

    def _remove_duplicates(self):
        """Удаляет явные и неявные дубликаты заказов."""

        # Сохраняем количество записей до удаления дубликатов
        len_data = len(self.data)

        # Определяем признаки для поиска дубликатов
        keys = [
            'user_id',
            'order_ts',
            'device_type_canonical',
            'service_name',
            'event_id',
            'revenue_rub',
            'tickets_count'
        ]

        # Удаляем дубликаты с сохранением первого заказа
        self.data = (
            self.data.sort_values('order_id')
            .drop_duplicates(subset=keys)
            .copy()
        )

        # Записываем количество удалённых записей
        self.duplicates_count = len_data - len(self.data)

        # Проверяем уникальность идентификаторов заказов
        if not self.data['order_id'].is_unique:
            raise ValueError('Обнаружены повторяющиеся order_id')
        
    def _filter_revenue(self):
        """Удаляет отрицательную выручку и значения выше 99-го перцентиля."""

        negative = self.data['revenue_rub'].lt(0)

         # Сохраняем количество отрицательных значений выручки
        self.negative_count = negative.sum()

        # Удаляем заказы с отрицательной выручкой
        self.data = self.data.loc[~negative].copy()

        # Сохраняем 99-й перцентиль выручки
        self.revenue_p99 = self.data['revenue_rub'].quantile(0.99)

        # Сохраняем количество выбросов по выручке
        self.outliers_count = (
            self.data['revenue_rub'].gt(self.revenue_p99).sum()
        )

        # Удаляем выбросы по выручке
        self.data = self.data.loc[
            self.data['revenue_rub'] <= self.revenue_p99
        ].copy()

        # Проверяем корректность фильтрации
        if not self.data['revenue_rub'].between(0, self.revenue_p99).all():
            raise ValueError('Обнаружены некорректные значения выручки')
    
    def _calculate_intervals(self):
        """Пересчитывает интервалы между покупками пользователей."""

        # Сортируем данные по пользователю, дате и идентификатору заказа
        self.data = self.data.sort_values(
            ['user_id', 'order_ts', 'order_id']
        ).copy()

        # Вычисляем разницу в днях между текущим и предыдущим заказом для каждого пользователя
        self.data['days_since_prev'] = (
            self.data.groupby('user_id')['order_dt']
            .diff()
            .dt.days
        )

        # Проверить отсутствие отрицательных интервалов
        if (self.data['days_since_prev'] < 0).any():
            raise ValueError('Обнаружены отрицательные интервалы между заказами')

        # Проверяем корректность расположения пропусков
        first_orders = ~self.data['user_id'].duplicated()
        if not self.data['days_since_prev'].isna().equals(first_orders):
            raise ValueError(
                'Обнаружены некорректные пропуски в интервалах между заказами'
            )
        
    def process_data(self):
        """Выполняет предобработку данных."""

        if self.data is None or self.currency_data is None:
            raise ValueError('Сначала необходимо загрузить данные')
        
        self._convert_types()
        self._convert_currency()
        self._remove_duplicates()
        self._filter_revenue()
        self._calculate_intervals()

        return self.data

    def create_user_profiles(self):
        """Формирует агрегированные профили пользователей."""

        # Проверяем наличие обработанных данных
        if self.data is None:
            raise ValueError('Сначала необходимо обработать данные')    

        # Сортируем заказы по пользователю, времени и идентификатору
        self.data = self.data.sort_values(
            ['user_id', 'order_ts', 'order_id']
        ).copy()

        # Создаем профиль пользователя
        self.user_profile = self.data.groupby('user_id').agg(
            first_order_date=('order_dt', 'min'),
            last_order_date=('order_dt', 'max'),
            first_order_device=('device_type_canonical', lambda s: s.iloc[0]),
            first_order_region=('region_name', lambda s: s.iloc[0]),
            first_order_event_type=('event_type_main', lambda s: s.iloc[0]),
            avg_revenue=('revenue_rub', 'mean'),
            avg_time_between_orders=('days_since_prev', 'mean'),
            orders_count=('order_id', 'size') # Считаем количество заказов для каждого пользователя
        )

        # Добавление бинарного признака is_two
        self.user_profile['is_two'] = self.user_profile['orders_count'] >= 2

        # Сохраняем исходное количество пользователей
        self.initial_users = len(self.user_profile)

        # Проверяем уникальность пользователей
        if not self.user_profile.index.is_unique:
            raise ValueError('Обнаружены повторяющиеся пользователи')

        # Проверяем соответствие количества заказов
        if self.user_profile['orders_count'].sum() != len(self.data):
            raise ValueError('Количество заказов в профилях не совпадает с исходным')

        self.user_profile['first_order_weekday'] = (
            self.user_profile['first_order_date'].dt.dayofweek
        )

        self.user_profile['first_order_weekday_name'] = (
            self.user_profile['first_order_weekday'].map(self.WEEKDAY_NAMES)
        )

        return self.user_profile

    def calculate_metrics(self):
        """Рассчитывает основные статистические показатели пользователей."""

        # Проверяем наличие обработанных профилей пользователей
        if self.user_profile is None or self.user_profile.empty:
            raise ValueError('Сначала необходимо создать профили пользователей')
        
        # Создаём локальную переменную для удобства работы
        profile = self.user_profile

        metrics = {
            'users_count': len(profile),
            'total_orders': profile['orders_count'].sum(),
            'return_rate': profile['is_two'].mean(),
            'mean_orders': profile['orders_count'].mean(),
            'median_orders': profile['orders_count'].median(),
            'avg_revenue': (
                (profile['avg_revenue'] * profile['orders_count']).sum()
                / profile['orders_count'].sum()
            ),
            'avg_time_between_orders': profile['avg_time_between_orders'].mean(),
            'median_time_between_orders': profile['avg_time_between_orders'].median(),
        }

        return metrics

    def filter_user_profiles(self):
        """Исключает пользователей с аномально высоким числом заказов."""

        # Проверяем наличие профилей пользователей
        if self.user_profile is None or self.user_profile.empty:
            raise ValueError('Сначала необходимо создать профили пользователей')

        # Проверяем отсутствие отрицательной средней выручки
        if (self.user_profile['avg_revenue'] < 0).any():
            raise ValueError('Обнаружены пользователи с отрицательной средней выручкой')    

        # Рассчитываем 95-й перцентиль количества заказов
        self.orders_p95 = self.user_profile['orders_count'].quantile(0.95)

        # Создаём логическую маску пользователей, количество заказов которых превышает порог
        high_order_users = self.user_profile['orders_count'] > self.orders_p95

        # Подсчитываем количество исключаемых пользователей
        self.removed_users = high_order_users.sum()

        # Подсчитываем количество заказов исключаемых пользователей
        self.removed_orders = self.user_profile.loc[
            high_order_users, 'orders_count'
        ].sum()

        # Фильтруем self.user_profile. Оставляем пользователей с количеством заказов <= порога
        self.user_profile = self.user_profile.loc[
            ~high_order_users
        ].copy()

        # Проверяем результат фильтрации
        if (self.user_profile['orders_count'] > self.orders_p95).any():
            raise ValueError(
                'Обнаружены пользователи с количеством заказов выше порога'
            )
        
        return self.user_profile

    def calculate_retention(self, column):
        """Рассчитывает долю повторных покупателей по сегментам."""
        
        # Проверяем наличие обработанных профилей пользователей
        if self.user_profile is None:
            raise ValueError('Сначала необходимо создать профили пользователей')

        # Проверяем наличие указанного столбца в профиле пользователя
        if column not in self.user_profile.columns:
            raise ValueError(f'Столбец {column} отсутствует в профиле пользователя')

        # Находим общее количество пользователей
        total_users = len(self.user_profile)

        # Группируем пользователей по указанному столбцу и рассчитываем долю повторных покупателей
        retention = (
            self.user_profile.groupby(column).agg(
                users_count=('orders_count', 'size'),
                ratio_users_count=('orders_count', lambda s: len(s) / total_users),
                returned_users=('is_two', 'sum'),
                return_rate=('is_two', 'mean')
            ).sort_values('users_count', ascending=False)
        )

        return retention

    def check_event_hypothesis(self):
        """Сравнивает возврат пользователей после спорта и концертов."""

        retention = self.calculate_retention(
            'first_order_event_type'
        )

        sport_rate = retention.loc['спорт', 'return_rate']
        concert_rate = retention.loc['концерты', 'return_rate']

        difference = sport_rate - concert_rate

        result = {
            'sport_users': retention.loc['спорт', 'users_count'],
            'concert_users': retention.loc['концерты', 'users_count'],
            'sport_rate': sport_rate,
            'concert_rate': concert_rate,
            'difference': difference,
            'hypothesis_supported': sport_rate > concert_rate
        }

        return result

    def check_region_hypothesis(self):
        """Сравнивает возврат в крупнейших и остальных регионах."""

        # Рассчитываем Retention по регионам
        retention_region = self.calculate_retention(
            'first_order_region'
        )

        # Определяем 10 крупнейших регионов по числу пользователей
        top_regions = retention_region.nlargest(
            10, 'users_count'
        )

        # Исключаем пользователей с неизвестным регионом
        region_data = self.user_profile.dropna(
            subset=['first_order_region']
        ).copy()

        # Определяем принадлежность пользователей к топ-10 регионов
        in_top_10 = region_data['first_order_region'].isin(
            top_regions.index
        )

        # Разделяем пользователей на две группы
        region_data['region_group'] = in_top_10.map({
            True: 'Топ-10 регионов',
            False: 'Остальные регионы'
        })

        # Рассчитываем показатели для каждой группы
        region_comparison = region_data.groupby('region_group').agg(
            users_count=('orders_count', 'size'),
            returned_users=('is_two', 'sum'),
            return_rate=('is_two', 'mean')
        )

        # Проверяем наличие обеих групп
        if len(region_comparison) < 2:
            raise ValueError('Недостаточно регионов для сравнения')

        # Получаем доли повторных покупателей
        top_rate = region_comparison.loc[
            'Топ-10 регионов', 'return_rate'
        ]

        other_rate = region_comparison.loc[
            'Остальные регионы', 'return_rate'
        ]

        # Рассчитываем разницу между группами
        difference = top_rate - other_rate

        # Формируем результаты проверки гипотезы
        result = {
            'top_regions_return_rate': top_rate,
            'other_regions_return_rate': other_rate,
            'difference': difference,
            'hypothesis_supported': top_rate > other_rate
        }

        return result

    def analyze_revenue(self):
        """Сравнивает выручку разовых и повторных покупателей."""

        revenue_summary = self.user_profile.groupby('is_two')['avg_revenue'].agg(
            users_count='count',
            mean_revenue='mean',
            median_revenue='median',
            first_quartile=lambda x: x.quantile(0.25),
            third_quartile=lambda x: x.quantile(0.75)
        ).rename(index={False: 'Разовые покупатели', True: 'Повторные покупатели'})

        return revenue_summary

    def analyze_weekday(self):
        """Рассчитывает возврат пользователей по дням недели."""

        weekday_summary = self.calculate_retention(
            'first_order_weekday'
        ).sort_index()

        return weekday_summary.rename(index=self.WEEKDAY_NAMES)

    def calculate_correlation(self):
        """Рассчитывает связь признаков пользователей с числом заказов."""

        # Создаём копию профиля пользователей
        profile_corr = self.user_profile.copy()

        # Определяем дату начала периода наблюдения
        start_date = profile_corr['first_order_date'].min()

        # Преобразуем даты в количество дней от начала наблюдения
        profile_corr['first_order_day'] = (
            profile_corr['first_order_date'] - start_date
        ).dt.days

        profile_corr['last_order_day'] = (
            profile_corr['last_order_date'] - start_date
        ).dt.days

        # Определяем признаки, известные при первой покупке
        first_order_features = [
            'first_order_day',
            'first_order_weekday_name',
            'first_order_device',
            'first_order_region',
            'first_order_event_type'
        ]

        # Определяем признаки, рассчитанные по истории покупок
        history_features = [
            'last_order_day',
            'avg_revenue',
            'avg_time_between_orders'
        ]

        # Объединяем признаки в общий список
        features = first_order_features + history_features

        # Определяем интервальные признаки
        interval_features = [
            'first_order_day',
            'last_order_day',
            'avg_revenue',
            'avg_time_between_orders'
        ]

        # Рассчитываем матрицу корреляции для исходного числа заказов
        matrix_orders = profile_corr[
            features + ['orders_count']
        ].phik_matrix(
            interval_cols=interval_features + ['orders_count']
        )

        # Извлекаем коэффициенты связи с количеством заказов
        phik_orders = matrix_orders.loc[features, 'orders_count']

        # Разделяем пользователей на сегменты по количеству заказов
        profile_corr['orders_segment'] = pd.cut(
            profile_corr['orders_count'],
            bins=[0, 1, 2, 4, float('inf')],
            labels=['1 заказ', '2 заказа', '3–4 заказа', '5 и более']
        )

        # Проверяем корректность распределения пользователей по сегментам
        if profile_corr['orders_segment'].isna().any():
            raise ValueError('Обнаружены пользователи без сегмента')

        # Рассчитываем матрицу корреляции для сегментов пользователей
        matrix_segments = profile_corr[
            features + ['orders_segment']
        ].phik_matrix(
            interval_cols=interval_features
        )

        # Извлекаем коэффициенты связи с сегментами пользователей
        phik_segments = matrix_segments.loc[features, 'orders_segment']

        # Объединяем результаты двух расчётов в одну таблицу
        comparison = pd.concat(
            [
                phik_orders.rename('orders_count'),
                phik_segments.rename('orders_segment')
            ],
            axis=1
        )

        # Сортируем признаки по убыванию силы связи с сегментами
        comparison = comparison.sort_values(
            by='orders_segment',
            ascending=False
        )

        return comparison