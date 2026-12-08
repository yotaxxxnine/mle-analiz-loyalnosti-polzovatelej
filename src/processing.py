# Импортируем библиотеки
import pandas as pd

# Загружаем библиотеки для визуализации данных
from matplotlib import pyplot as plt
import seaborn as sns

import psycopg2
from sqlalchemy import create_engine 

# Загружаем библиотеки для работы со скрытыми параметрами
import os
from dotenv import load_dotenv

# Загружаем библиотеку для расчёта коэффициента корреляции phi_k
from phik import phik_matrix


class DataProcessor:
    def __init__(self):
    # Инициализация атрибутов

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

        # Инициализируем показатели предобработки
        self.initial_orders = 0
        self.duplicates_count = 0
        self.negative_count = 0
        self.outliers_count = 0
        self.revenue_p99 = None

    def extract_data(self):
    # Выгрузка данных из SQL и сохранение в CSV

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
        # Чтение CSV-файла с заказами
        self.data = pd.read_csv(self.data_path)

         # Сохраняем исходное количество заказов
        self.initial_orders = len(self.data)

    def load_currency_data(self):
        # Чтение CSV-файла с курсами валют
        self.currency_data = pd.read_csv(self.currency_path)

    def _convert_types(self):
        # Преобразование типов данных
        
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
        # Конвертация тенге в рубли
        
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
        self.data= self.data.merge(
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